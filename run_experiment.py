"""Runs the benchmark and writes outputs/. Python 3.10+, standard library only.

Grid: field omission 5/15/30%, shared outage 0/10/25% of episodes, missingness at random (mnar = 1) or informative
(mnar = 3: a role that skipped its duty loses fields three times as often). For every cell the EM auditors are fitted
on unlabelled training episodes (seeds 11, 22, 33) and every rule is scored on test seeds 44-88 (400 episodes each).
"""
from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path
from typing import Dict, List

from audit_ledger import (BAYES_THRESHOLD, COST_FN, COST_FP, FIELDS_PER_ROLE, ORACLE, RECOLLECT_COST, ROLES,
                          decide_with_recollect, fit_em, gap_probability_model, make_episode, metrics, predict)

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "outputs"
MISSING_RATES = [0.05, 0.15, 0.30]
OUTAGE_RATES = [0.0, 0.10, 0.25]
MNAR = [1.0, 3.0]
TRAIN_SEEDS = [11, 22, 33]
TEST_SEEDS = [44, 55, 66, 77, 88]
TRAIN_EPISODES = 300
TEST_EPISODES = 400
RULES = ["strict_complete", "optimistic_missing", "pessimistic_missing", "probability_oracle", "probability_em",
         "probability_em_mnar", "em_mnar_with_recollect"]


def episodes(seed: int, n: int, mr: float, orate: float, mnar: float):
    return [make_episode(seed * 100000 + i, mr, orate, mnar) for i in range(n)]


def score(rule: str, eps, params: Dict) -> Dict:
    labels = [e.true_gap for e in eps]
    if rule in ("strict_complete", "optimistic_missing", "pessimistic_missing"):
        return metrics(labels, [predict(e, rule) for e in eps])
    if rule == "em_mnar_with_recollect":
        probs = [gap_probability_model(e, params["probability_em_mnar"]) for e in eps]
        decisions = [decide_with_recollect(p) for p in probs]
        # A re-collected episode is settled correctly at RECOLLECT_COST.
        preds = [y if d == "recollect" else int(d == "flag") for d, y in zip(decisions, labels)]
        m = metrics(labels, preds)
        n_re = sum(d == "recollect" for d in decisions)
        m["recollect_rate"] = n_re / len(eps)
        m["weighted_cost"] = m["weighted_cost"] + RECOLLECT_COST * n_re
        return m
    p = params[rule]
    m = metrics(labels, [int(gap_probability_model(e, p) >= BAYES_THRESHOLD) for e in eps])
    m["recollect_rate"] = 0.0
    return m


def main() -> None:
    OUT.mkdir(exist_ok=True)
    per_seed: List[Dict] = []
    fitted: Dict[str, Dict] = {}
    data: List[Dict] = []
    for mnar in MNAR:
        for mr in MISSING_RATES:
            for orate in OUTAGE_RATES:
                train = [e for s in TRAIN_SEEDS for e in episodes(s, TRAIN_EPISODES, mr, orate, mnar)]
                params = {"probability_oracle": ORACLE.__class__(m_done=mr, m_skip=mr),  # knows rates, assumes MCAR
                          "probability_em": fit_em(train, mnar_aware=False),
                          "probability_em_mnar": fit_em(train, mnar_aware=True)}
                fitted[f"mnar={mnar} missing={mr} outage={orate}"] = {k: v.__dict__ for k, v in params.items()}
                for seed in TEST_SEEDS:
                    eps = episodes(seed, TEST_EPISODES, mr, orate, mnar)
                    if mnar == 1.0 and mr == 0.15:
                        for i, e in enumerate(eps):
                            row = {"seed": seed, "episode_id": f"{seed}-{i}", "missing_rate": mr,
                                   "shared_outage_rate": orate, "true_responsibility_gap": e.true_gap,
                                   "skipped_role": e.skipped_role or "", "shared_outage": int(e.outage)}
                            for r in ROLES:
                                for k, v in enumerate(e.logs[r]):
                                    row[f"{r}_field{k + 1}"] = "" if v is None else int(v)
                            data.append(row)
                    for rule in RULES:
                        per_seed.append({"mnar": mnar, "missing_rate": mr, "shared_outage_rate": orate, "seed": seed,
                                         "rule": rule, **score(rule, eps, params)})
    with (OUT / "metrics_by_seed.csv").open("w", newline="") as f:
        keys = sorted({k for r in per_seed for k in r}, key=lambda k: list(per_seed[0]).index(k)
                      if k in per_seed[0] else 99)
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(per_seed)
    with (OUT / "synthetic_test_dataset.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)
    (OUT / "fitted_parameters.json").write_text(json.dumps(fitted, indent=1))

    groups: Dict[tuple, List[Dict]] = {}
    for r in per_seed:
        groups.setdefault((r["mnar"], r["missing_rate"], r["shared_outage_rate"], RULES.index(r["rule"])), []).append(r)
    summary = []
    lines = ["# Results", "",
             "Synthetic benchmark only, not evidence about real systems or language models. Mean over test seeds "
             f"{', '.join(map(str, TEST_SEEDS))} ({TEST_EPISODES} episodes each); range is the lowest and highest "
             f"seed. Cost: missed gap {COST_FN}, false alarm {COST_FP}, re-collecting logs {RECOLLECT_COST}.", "",
             "| MNAR | Missing | Shared outage | Rule | Recall mean (range) | FPR mean (range) | Re-collected | "
             "Weighted cost mean |", "|---:|---:|---:|---|---:|---:|---:|---:|"]
    for (mnar, mr, orate, ri), rs in sorted(groups.items()):
        rec, fpr = [x["recall"] for x in rs], [x["fpr"] for x in rs]
        cost = statistics.mean(x["weighted_cost"] for x in rs)
        rr = statistics.mean(x.get("recollect_rate", 0.0) or 0.0 for x in rs)
        summary.append({"mnar": mnar, "missing_rate": mr, "shared_outage_rate": orate, "rule": RULES[ri],
                        "recall": statistics.mean(rec), "fpr": statistics.mean(fpr), "recollect_rate": rr,
                        "weighted_cost": cost})
        lines.append(f"| {mnar:g} | {mr:.2f} | {orate:.2f} | {RULES[ri]} | {statistics.mean(rec):.3f} "
                     f"({min(rec):.3f}-{max(rec):.3f}) | {statistics.mean(fpr):.3f} ({min(fpr):.3f}-{max(fpr):.3f}) | "
                     f"{rr * 100:.1f}% | {cost:.1f} |")
    (OUT / "results_summary.md").write_text("\n".join(lines) + "\n")
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1))
    (OUT / "dataset_card.md").write_text(
        "# Dataset card\n\n`synthetic_test_dataset.csv` is written by `run_experiment.py` for the 15% omission, "
        "missing-at-random cells. One row per simulated test episode: the true label (was a duty skipped, and by "
        f"which role), whether a shared outage happened, and the nine logged fields ({len(ROLES)} roles x "
        f"{FIELDS_PER_ROLE} fields; 1 = log says done, 0 = log says not done, blank = missing).\n\n"
        "It is generated from fixed seeds and is the same on every run. It is not collected from real users, "
        "deployed systems or language models. Use it for teaching and for testing audit methods, not for claims "
        "about real systems.\n")
    print(f"Wrote {len(per_seed)} metric rows to {OUT}")


if __name__ == "__main__":
    main()
