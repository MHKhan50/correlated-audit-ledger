from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audit_ledger import (
    ORACLE,
    Episode,
    Params,
    decide_with_recollect,
    fit_em,
    gap_probability,
    gap_probability_model,
    make_episode,
    metrics,
    predict,
    state_posteriors,
)

DONE = (True, True, True)
NOT_DONE = (False, False, False)
LOST = (None, None, None)


def ep(planner, executor, verifier, gap=1):
    return Episode(gap, None, False, {"planner": planner, "executor": executor, "verifier": verifier})


class SimulatorTests(unittest.TestCase):
    def test_same_seed_same_episode(self):
        self.assertEqual(make_episode(12, 0.1, 0.1), make_episode(12, 0.1, 0.1))

    def test_shared_outage_removes_executor_and_verifier_together(self):
        e = make_episode(3, 0.0, 1.0)
        self.assertTrue(e.outage)
        self.assertEqual(e.logs["executor"], LOST)
        self.assertEqual(e.logs["verifier"], LOST)
        self.assertNotIn(None, e.logs["planner"])

    def test_no_missing_fields_without_omission_or_outage(self):
        self.assertEqual(make_episode(5, 0.0, 0.0).missing_fields(), 0)


class RuleTests(unittest.TestCase):
    def test_strict_does_not_judge_incomplete_logs(self):
        self.assertEqual(predict(ep(DONE, (False, False, None), DONE), "strict_complete"), 0)
        self.assertEqual(predict(ep(DONE, NOT_DONE, DONE), "strict_complete"), 1)

    def test_optimistic_counts_missing_as_done(self):
        self.assertEqual(predict(ep(DONE, (False, None, None), DONE), "optimistic_missing"), 0)
        self.assertEqual(predict(ep(DONE, (False, False, None), DONE), "optimistic_missing"), 1)

    def test_pessimistic_counts_missing_as_not_done(self):
        self.assertEqual(predict(ep(DONE, LOST, LOST, gap=0), "pessimistic_missing"), 1)

    def test_probability_ignores_missing_fields(self):
        clean = gap_probability(ep(DONE, DONE, DONE))
        outage = gap_probability(ep(DONE, LOST, LOST))
        self.assertLess(clean, 0.01)
        self.assertGreater(outage, clean)
        self.assertAlmostEqual(gap_probability(ep(LOST, LOST, LOST)), 0.35)

    def test_unknown_rule(self):
        with self.assertRaises(ValueError):
            predict(ep(DONE, DONE, DONE), "nope")


class ModelTests(unittest.TestCase):
    def test_model_matches_closed_form_when_missingness_is_uninformative(self):
        for e in (ep(DONE, (False, None, True), DONE), ep(NOT_DONE, DONE, (None, None, False))):
            self.assertAlmostEqual(gap_probability_model(e, ORACLE), gap_probability(e), places=9)

    def test_posteriors_sum_to_one_and_outage_fields_are_ignored(self):
        e = ep(DONE, LOST, LOST)
        post = state_posteriors(e, Params(m_done=0.1, m_skip=0.5))
        self.assertAlmostEqual(sum(post), 1.0)
        # In an outage the lost executor/verifier fields say nothing, even under an informative-missingness model.
        self.assertAlmostEqual(post[2], post[3])

    def test_informative_missingness_raises_suspicion(self):
        e = ep(DONE, (None, None, True), DONE)
        self.assertGreater(gap_probability_model(e, Params(m_done=0.1, m_skip=0.6)),
                           gap_probability_model(e, Params(m_done=0.1, m_skip=0.1)))

    def test_mnar_makes_skipped_roles_lose_more_fields(self):
        eps = [make_episode(i, 0.2, 0.0, mnar=3.0) for i in range(3000)]
        lost_skip = [sum(v is None for v in e.logs[e.skipped_role]) for e in eps if e.skipped_role]
        lost_done = [sum(v is None for v in e.logs[r]) for e in eps for r in e.logs if r != e.skipped_role]
        self.assertGreater(sum(lost_skip) / len(lost_skip), 2.5 * sum(lost_done) / len(lost_done))

    def test_em_recovers_parameters(self):
        eps = [make_episode(i, 0.15, 0.1, mnar=3.0) for i in range(1500)]
        p = fit_em(eps, mnar_aware=True)
        self.assertAlmostEqual(p.accuracy, 0.9, delta=0.02)
        self.assertAlmostEqual(p.gap_rate, 0.35, delta=0.05)
        self.assertAlmostEqual(p.m_skip / p.m_done, 3.0, delta=0.6)
        tied = fit_em(eps, mnar_aware=False)
        self.assertEqual(tied.m_done, tied.m_skip)

    def test_recollect_decision_regions(self):
        self.assertEqual(decide_with_recollect(0.01), "clear")
        self.assertEqual(decide_with_recollect(0.3), "recollect")
        self.assertEqual(decide_with_recollect(0.9), "flag")


class MetricTests(unittest.TestCase):
    def test_perfect(self):
        self.assertEqual(metrics([0, 1], [0, 1])["f1"], 1)

    def test_missed_gap_costs_five_false_alarm_one(self):
        self.assertEqual(metrics([1], [0])["weighted_cost"], 5)
        self.assertEqual(metrics([0], [1])["weighted_cost"], 1)


if __name__ == "__main__":
    unittest.main()
