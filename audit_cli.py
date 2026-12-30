"""Command line for auditing real agent logs.

python audit_cli.py demo                                  # the built-in example
python audit_cli.py check LOG.jsonl DUTIES.json [--heartbeat 300] [--out out]
python audit_cli.py verify LOG.jsonl [--anchor HEAD]
python audit_cli.py otel TRACES.json --out events.jsonl   # OpenTelemetry spans to a hash-chained log
python audit_cli.py retain LOG.jsonl --keep-after T --out new.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import ledger_runtime as L


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="audit_cli", description="Audit duties in real multi-agent logs")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo")
    d.add_argument("--out", type=Path, default=Path("out"))
    c = sub.add_parser("check")
    c.add_argument("log", type=Path)
    c.add_argument("duties", type=Path)
    c.add_argument("--heartbeat", type=float, help="seconds between heartbeats, to find silent logs")
    c.add_argument("--align", help="reference agent: correct clock offsets from send/receive pairs first")
    c.add_argument("--out", type=Path, default=Path("out"))
    v = sub.add_parser("verify")
    v.add_argument("log", type=Path)
    v.add_argument("--anchor")
    o = sub.add_parser("otel")
    o.add_argument("traces", type=Path)
    o.add_argument("--out", type=Path, default=Path("events.jsonl"))
    o.add_argument("--mask", action="store_true", help="mask emails, phones, NI numbers and CNICs")
    r = sub.add_parser("retain")
    r.add_argument("log", type=Path)
    r.add_argument("--keep-after", type=float, required=True)
    r.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)

    if a.cmd == "verify":
        ok, why = L.Ledger.load(a.log).verify(a.anchor)
        print(("OK: " if ok else "TAMPERED: ") + why)
        return 0 if ok else 1
    if a.cmd == "otel":
        led = L.Ledger()
        for e in L.from_otel(json.loads(a.traces.read_text(encoding="utf-8"))):
            e = L.mask(e) if a.mask else e
            led.append(**e)
        led.save(a.out)
        print(f"{len(led.records)} events written to {a.out}; head {led.head[:16]}")
        return 0
    if a.cmd == "retain":
        new, seal = L.retain(L.Ledger.load(a.log), a.keep_after)
        new.save(a.out)
        print(f"dropped {seal['dropped']} old records; sealed at {seal['head_at_cut'][:16]}")
        return 0
    if a.cmd == "demo":
        events = L.demo_events()
        duties = [L.Duty("refund approval", {"action": "refund"}, {"action": "approve", "agent": "approver"}, 3600)]
        heartbeat = 300.0
    else:
        events = L.Ledger.load(a.log).events()
        duties = L.load_duties(a.duties)
        heartbeat = a.heartbeat
        if a.align:
            events = L.align(events, L.clock_offsets(events, a.align))
    results = L.check_duties(events, duties, heartbeat)
    quiet = L.silences(events, heartbeat) if heartbeat else []
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "duty_audit.md").write_text(L.report_md(results, quiet), encoding="utf-8")
    (a.out / "duty_audit.html").write_text(L.dashboard(results, events), encoding="utf-8")
    (a.out / "duty_audit.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    bad = [x for x in results if x["status"] != "done"]
    print(f"{len(results)} duties: {len(results) - len(bad)} done, "
          f"{sum(x['status'] == 'skipped' for x in bad)} skipped, {sum(x['status'] == 'unknown' for x in bad)} "
          f"unknown; written to {a.out}/duty_audit.md")
    return 1 if any(x["status"] == "skipped" for x in bad) else 0


if __name__ == "__main__":
    sys.exit(main())
