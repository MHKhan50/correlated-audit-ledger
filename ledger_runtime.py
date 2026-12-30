"""Using the audit study on real agent logs.

The benchmark (``audit_ledger.py``) asks how well an auditor finds a skipped duty when logs go missing. This module
does that job on real logs: a hash-chained ledger each agent writes to, heartbeats that show when a log went quiet,
clock alignment between agents, duties written in a small file, and for every duty one of three answers: done,
skipped, or "cannot tell, the log is missing", with the probability that it was skipped from the same model the
study uses. Plus OpenTelemetry import, masking, retention, reports and a dashboard.
"""
from __future__ import annotations

import hashlib
import json
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

GENESIS = "0" * 64
BLUE, YELLOW, GREEN, RED = "#1F5AA6", "#F2B705", "#5BAE5B", "#D62828"


# --------------------------------------------------------------------------- the ledger


class Ledger:
    """Append-only, hash-chained events: {agent, action, t, case, ...}. Removing, editing or reordering a record
    breaks the chain; keep the latest head hash somewhere the agents cannot write (an anchor) to catch cut-off tails."""

    def __init__(self, records: Optional[List[dict]] = None):
        self.records: List[dict] = list(records or [])

    @property
    def head(self) -> str:
        return self.records[-1]["hash"] if self.records else GENESIS

    def append(self, agent: str, action: str, t: float, case: str = "", **extra) -> dict:
        body = {"agent": agent, "action": action, "t": t, "case": case, **extra}
        rec = {"seq": len(self.records), "prev": self.head, "body": body}
        rec["hash"] = _h(rec["prev"], rec["seq"], body)
        self.records.append(rec)
        return rec

    def verify(self, anchor: Optional[str] = None) -> Tuple[bool, str]:
        prev = GENESIS
        for i, r in enumerate(self.records):
            if r.get("seq") != i or r.get("prev") != prev or _h(prev, i, r["body"]) != r.get("hash"):
                return False, f"record {i} altered, removed or out of order"
            prev = r["hash"]
        if anchor and prev != anchor:
            return False, "records missing from the end (head does not match the anchor)"
        return True, "ok"

    def events(self) -> List[dict]:
        return [r["body"] for r in self.records]

    def save(self, path: Path) -> None:
        Path(path).write_text("\n".join(json.dumps(r, sort_keys=True) for r in self.records) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Ledger":
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        return cls([json.loads(x) for x in lines if x.strip()])


def _h(prev: str, seq: int, body: dict) -> str:
    return hashlib.sha256((prev + json.dumps({"seq": seq, "body": body}, sort_keys=True)).encode()).hexdigest()


# --------------------------------------------------------------------------- heartbeats and clocks


def silences(events: Sequence[dict], every: float, slack: float = 2.0) -> List[dict]:
    """Stretches where an agent wrote nothing (no heartbeat, no action) for more than slack x every seconds."""
    by = defaultdict(list)
    for e in events:
        by[e["agent"]].append(e["t"])
    out = []
    for agent, ts in by.items():
        ts.sort()
        for a, b in zip(ts, ts[1:]):
            if b - a > slack * every:
                out.append({"agent": agent, "from": a, "to": b, "seconds": round(b - a, 1)})
    return sorted(out, key=lambda x: x["from"])


def clock_offsets(events: Sequence[dict], ref: str) -> Dict[str, float]:
    """Each agent's clock offset from `ref`, from messages both logged with the same `msg` id ('send' by one,
    'receive' by the other). The median of (receive time - send time) halves the travel delay in both directions,
    so offsets are estimated from pairs in both directions where present."""
    sends, recvs = {}, {}
    for e in events:
        if e.get("msg"):
            (sends if e["action"] == "send" else recvs if e["action"] == "receive" else {})[e["msg"]] = e
    diffs = defaultdict(list)
    for m, s in sends.items():
        r = recvs.get(m)
        if r and s["agent"] != r["agent"]:
            diffs[(s["agent"], r["agent"])].append(r["t"] - s["t"])
    out = {ref: 0.0}
    for (a, b), d in diffs.items():
        back = diffs.get((b, a))
        if back:
            off = (statistics.median(d) - statistics.median(back)) / 2  # b's clock minus a's clock
        else:
            off = statistics.median(d)  # includes the travel delay
        if a in out and b not in out:
            out[b] = out[a] + off
        elif b in out and a not in out:
            out[a] = out[b] - off
    return {k: round(v, 3) for k, v in out.items()}


def align(events: Sequence[dict], offsets: Dict[str, float]) -> List[dict]:
    return sorted(({**e, "t": e["t"] - offsets.get(e["agent"], 0.0)} for e in events), key=lambda e: e["t"])


# --------------------------------------------------------------------------- duties


@dataclass
class Duty:
    """When an event matches `trigger`, an event matching `requires` must follow for the same case within `within`
    seconds (e.g. every refund needs an 'approve' by the approver within an hour)."""

    name: str
    trigger: Dict[str, str]
    requires: Dict[str, str]
    within: float = 3600.0
    severity: str = "high"

    @staticmethod
    def match(e: dict, pattern: Dict[str, str]) -> bool:
        return all(str(e.get(k)) == str(v) for k, v in pattern.items())


def load_duties(path: Path) -> List[Duty]:
    return [Duty(**d) for d in json.loads(Path(path).read_text(encoding="utf-8"))]


def skip_probability(missing_fraction: float, prior: float = 0.35, m_done: float = 0.1, m_skip: float = 0.1) -> float:
    """Probability the duty was skipped when no record of it was found and the required agent's log was silent for
    `missing_fraction` of the window. If the duty was done, its record fell in the silent part (chance =
    missing_fraction); if skipped, no record was certain. A silent log is m_skip/m_done times as likely when the duty
    was skipped (the study's informative missingness; 1 when missingness carries no evidence)."""
    f = min(1.0, max(1e-9, missing_fraction))
    r = m_skip / m_done if m_done > 0 else 1.0
    return prior * r / (prior * r + (1 - prior) * f)


def check_duties(events: Sequence[dict], duties: Sequence[Duty], heartbeat: Optional[float] = None,
                 prior: float = 0.35, m_done: float = 0.1, m_skip: float = 0.3) -> List[dict]:
    """For every triggered duty: done, skipped, or unknown (the required agent's log was silent in the window).
    The default m_skip > m_done follows the study's warning that logs tend to go missing exactly when a duty
    was skipped; set them equal if that is not a worry."""
    evs = sorted(events, key=lambda e: e["t"])
    quiet = silences(evs, heartbeat) if heartbeat else []
    out = []
    for d in duties:
        req_agent = d.requires.get("agent")
        for e in evs:
            if not Duty.match(e, d.trigger):
                continue
            end = e["t"] + d.within
            hit = next((x for x in evs if e["t"] <= x["t"] <= end and x.get("case") == e.get("case")
                        and Duty.match(x, d.requires)), None)
            row = {"duty": d.name, "case": e.get("case"), "t": e["t"], "severity": d.severity}
            if hit:
                row.update(status="done", by=hit["agent"], after_s=round(hit["t"] - e["t"], 1))
            else:
                gap = sum(max(0.0, min(end, q["to"]) - max(e["t"], q["from"])) for q in quiet
                          if q["agent"] == req_agent)
                frac = gap / d.within if d.within else 0.0
                if frac > 0.2:
                    p = skip_probability(frac, prior=prior, m_done=m_done, m_skip=m_skip)
                    row.update(status="unknown", missing_share=round(frac, 2), p_skipped=round(p, 3),
                               action="ask the agent to re-send its log for this window")
                else:
                    row.update(status="skipped", p_skipped=1.0)
            out.append(row)
    return out


# --------------------------------------------------------------------------- import, masking, retention


def from_otel(doc: dict) -> List[dict]:
    """OpenTelemetry OTLP/JSON spans to events: agent = service.name, action = span name, case = trace id."""
    out = []
    for rs in doc.get("resourceSpans", []):
        attrs = {a["key"]: list(a["value"].values())[0] for a in rs.get("resource", {}).get("attributes", [])}
        agent = attrs.get("service.name", "unknown")
        for ss in rs.get("scopeSpans", []):
            for sp in ss.get("spans", []):
                extra = {a["key"]: list(a["value"].values())[0] for a in sp.get("attributes", [])}
                out.append({"agent": agent, "action": sp.get("name", ""), "t": int(sp["startTimeUnixNano"]) / 1e9,
                            "case": sp.get("traceId", ""), **{k.replace(".", "_"): v for k, v in extra.items()}})
    return sorted(out, key=lambda e: e["t"])


MASKS = [(re.compile(r"[\w.+-]+@([\w-]+\.)+[A-Za-z]{2,}"), "[email]"),
         (re.compile(r"\b\d{5}-\d{7}-\d\b"), "[cnic]"),
         (re.compile(r"\b[A-Z]{2}\d{6}[A-D]\b"), "[ni-number]"),
         (re.compile(r"\+?\d[\d ()-]{8,}\d"), "[phone]")]


def mask(value):
    if isinstance(value, str):
        for rx, rep in MASKS:
            value = rx.sub(rep, value)
        return value
    if isinstance(value, dict):
        return {k: (v if k in ("agent", "action", "t", "case") else mask(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def retain(ledger: Ledger, keep_after: float) -> Tuple[Ledger, dict]:
    """A new ledger with events from `keep_after` on, and a seal of what was dropped (count and the head hash at the
    cut), so the shorter log can still be tied to the old one."""
    cut = next((i for i, r in enumerate(ledger.records) if r["body"]["t"] >= keep_after), len(ledger.records))
    seal = {"dropped": cut, "head_at_cut": ledger.records[cut - 1]["hash"] if cut else GENESIS}
    new = Ledger()
    new.append("ledger", "seal", keep_after, "", **seal)
    for r in ledger.records[cut:]:
        new.append(**r["body"])
    return new, seal


# --------------------------------------------------------------------------- reports


def report_md(results: Sequence[dict], quiet: Sequence[dict] = (), title: str = "Duty audit") -> str:
    n = len(results)
    c = defaultdict(int)
    for r in results:
        c[r["status"]] += 1
    lines = [f"# {title}", "", f"{n} duties checked: {c['done']} done, {c['skipped']} skipped, {c['unknown']} cannot be "
             "told because a log is missing.", ""]
    bad = [r for r in results if r["status"] != "done"]
    if bad:
        lines += ["| Duty | Case | Status | Probability skipped | Next step |", "|---|---|---|---|---|"]
        for r in sorted(bad, key=lambda r: -r.get("p_skipped", 0)):
            lines.append(f"| {r['duty']} | {r['case']} | {r['status']} | {r.get('p_skipped', '')} | "
                         f"{r.get('action', 'find out why')} |")
    if quiet:
        lines += ["", "## Silent logs", ""] + [f"- {q['agent']}: {q['seconds']} s without a record" for q in quiet]
    lines += ["", "Record-keeping: every event carries its time, agent, action and case, and the log is "
              "hash-chained, which supports the automatic logging that high-risk AI systems must keep (EU AI Act, "
              "Article 12). Whether a system is high-risk is a legal question for its operator."]
    return "\n".join(lines) + "\n"


def dashboard(results: Sequence[dict], events: Sequence[dict]) -> str:
    agents = sorted({e["agent"] for e in events})
    counts = {a: sum(1 for e in events if e["agent"] == a) for a in agents}
    top = max(counts.values() or [1])
    bars = "".join(f'<text x="10" y="{40 + i * 26 + 13}" font-size="12">{a}</text><rect x="150" y="{40 + i * 26}" '
                   f'width="{400 * counts[a] / top:.0f}" height="18" fill="{BLUE}"/>' for i, a in enumerate(agents))
    st = defaultdict(int)
    for r in results:
        st[r["status"]] += 1
    tiles = "".join(f"<div style='display:inline-block;margin:6px;padding:12px 18px;color:#fff;background:{col}'>"
                    f"{name}: {st[key]}</div>" for key, name, col in (("done", "done", GREEN),
                                                                      ("unknown", "cannot tell", YELLOW),
                                                                      ("skipped", "skipped", RED)))
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Duty audit</title></head><body style='font-family"
            f":system-ui,sans-serif;max-width:760px;margin:2rem auto'><h1>Duty audit</h1>{tiles}<h2>Records per agent"
            f"</h2><svg width='640' height='{50 + 26 * len(agents)}' font-family='sans-serif'>{bars}</svg></body></html>")


def demo_events() -> List[dict]:
    """A small example: two refunds, one approved, one not; the approver's log goes quiet for the second."""
    ev = []
    for t in range(0, 7200, 300):
        if not 3600 <= t < 6600:
            ev.append({"agent": "approver", "action": "heartbeat", "t": float(t), "case": ""})
        ev.append({"agent": "cashier", "action": "heartbeat", "t": float(t), "case": ""})
    ev += [{"agent": "cashier", "action": "refund", "t": 600.0, "case": "A1"},
           {"agent": "approver", "action": "approve", "t": 900.0, "case": "A1"},
           {"agent": "cashier", "action": "refund", "t": 3700.0, "case": "A2"},
           {"agent": "cashier", "action": "refund", "t": 1500.0, "case": "A3"}]
    return sorted(ev, key=lambda e: e["t"])


__all__ = ["Ledger", "Duty", "check_duties", "silences", "clock_offsets", "from_otel", "mask", "retain", "field"]
