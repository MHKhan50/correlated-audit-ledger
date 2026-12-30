from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import audit_cli  # noqa: E402
import ledger_runtime as L  # noqa: E402

DUTY = L.Duty("refund approval", {"action": "refund"}, {"action": "approve", "agent": "approver"}, 3600)


class LedgerTest(unittest.TestCase):
    def test_chain_and_tamper(self):
        led = L.Ledger()
        for i in range(5):
            led.append("a", "x", float(i), "c")
        self.assertEqual(led.verify(), (True, "ok"))
        self.assertFalse(led.verify(anchor="f" * 64)[0])
        with tempfile.TemporaryDirectory() as d:
            led.save(Path(d) / "l.jsonl")
            back = L.Ledger.load(Path(d) / "l.jsonl")
        back.records[2]["body"]["action"] = "y"
        self.assertFalse(back.verify()[0])
        del led.records[1]
        self.assertFalse(led.verify()[0])

    def test_retain_keeps_a_seal(self):
        led = L.Ledger()
        for i in range(10):
            led.append("a", "x", float(i))
        new, seal = L.retain(led, 6)
        self.assertEqual(seal["dropped"], 6)
        self.assertEqual(new.records[0]["body"]["head_at_cut"], led.records[5]["hash"])
        self.assertTrue(new.verify()[0])


class DutyTest(unittest.TestCase):
    def test_done_skipped_unknown(self):
        res = {r["case"]: r for r in L.check_duties(L.demo_events(), [DUTY], heartbeat=300)}
        self.assertEqual(res["A1"]["status"], "done")
        self.assertEqual(res["A2"]["status"], "unknown")
        self.assertGreater(res["A3"]["p_skipped"], res["A2"]["p_skipped"] - 0.2)
        no_quiet = [e for e in L.demo_events()] + [
            {"agent": "approver", "action": "heartbeat", "t": float(t), "case": ""} for t in range(3600, 6600, 300)]
        res2 = {r["case"]: r for r in L.check_duties(no_quiet, [DUTY], heartbeat=300)}
        self.assertEqual(res2["A2"]["status"], "skipped")

    def test_skip_probability(self):
        self.assertAlmostEqual(L.skip_probability(1.0), 0.35)
        self.assertGreater(L.skip_probability(1.0, m_skip=0.3), 0.35)
        self.assertGreater(L.skip_probability(0.25), L.skip_probability(0.75))

    def test_silences_and_clocks(self):
        q = L.silences(L.demo_events(), 300)
        self.assertEqual(q[0]["agent"], "approver")
        ev = []
        for i in range(10):
            ev.append({"agent": "a", "action": "send", "t": 100.0 * i, "msg": f"m{i}"})
            ev.append({"agent": "b", "action": "receive", "t": 100.0 * i + 30 + 1, "msg": f"m{i}"})
            ev.append({"agent": "b", "action": "send", "t": 100.0 * i + 50, "msg": f"n{i}"})
            ev.append({"agent": "a", "action": "receive", "t": 100.0 * i + 50 - 30 + 1, "msg": f"n{i}"})
        off = L.clock_offsets(ev, "a")
        self.assertAlmostEqual(off["b"], 30.0, places=3)
        self.assertEqual(L.align(ev, off)[1]["t"] >= 0, True)


class ImportTest(unittest.TestCase):
    def test_otel_and_mask(self):
        doc = {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "planner"}}]},
               "scopeSpans": [{"spans": [{"name": "refund", "startTimeUnixNano": "2000000000",
                                          "traceId": "abc", "attributes": [{"key": "user.email",
                                                                             "value": {"stringValue": "x@y.com"}}]}]}]}]}
        ev = L.from_otel(doc)
        self.assertEqual((ev[0]["agent"], ev[0]["action"], ev[0]["t"], ev[0]["case"]), ("planner", "refund", 2.0, "abc"))
        self.assertEqual(L.mask(ev[0])["user_email"], "[email]")
        self.assertEqual(L.mask("CNIC 35202-1234567-1 tel +44 7700 900123"), "CNIC [cnic] tel [phone]")

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            self.assertEqual(audit_cli.main(["demo", "--out", str(out)]), 0)
            self.assertIn("cannot be told", (out / "duty_audit.md").read_text())
            led = L.Ledger()
            for e in L.demo_events():
                led.append(**e)
            led.save(out / "log.jsonl")
            self.assertEqual(audit_cli.main(["verify", str(out / "log.jsonl")]), 0)
            code = audit_cli.main(["check", str(out / "log.jsonl"), str(ROOT / "examples_duties.json"),
                                   "--heartbeat", "300", "--out", str(out)])
            self.assertIn(code, (0, 1))
            self.assertTrue(json.loads((out / "duty_audit.json").read_text()))


if __name__ == "__main__":
    unittest.main()
