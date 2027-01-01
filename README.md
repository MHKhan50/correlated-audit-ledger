# Correlated Audit Ledger

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24228794.svg)](https://doi.org/10.5281/zenodo.24228794)
[![tests](https://github.com/MHKhan50/correlated-audit-ledger/actions/workflows/tests.yml/badge.svg)](https://github.com/MHKhan50/correlated-audit-ledger/actions/workflows/tests.yml)

**Research question:** When the logs of several AI agents go missing, how well can an auditor still find a skipped
duty? Logs can go missing one field at a time, several agents at once (a shared outage), or more often exactly when
an agent skipped its duty. How do common ways of treating missing evidence trade missed gaps against false alarms?

This is a synthetic benchmark in Python (3.10+, standard library only; matplotlib for the figures). It does not call a
language model and uses no real logs. Its purpose is to test audit *methods* under controlled kinds of missing
evidence.

## Install and run

```bash
pip install -e .
python run_experiment.py
```

## Auditing real agent logs

The study above measures how well an auditor finds a skipped duty when logs go missing. `ledger_runtime.py` and
`audit_cli.py` apply it to real logs; the benchmark files and their results are unchanged.

```bash
python audit_cli.py demo                                        # built-in example
python audit_cli.py check log.jsonl examples_duties.json --heartbeat 300 [--align planner]
python audit_cli.py verify log.jsonl --anchor <head hash kept outside the agents' reach>
python audit_cli.py otel traces.json --out log.jsonl --mask     # OpenTelemetry spans to a hash-chained log
python audit_cli.py retain log.jsonl --keep-after 1767225600 --out log_2026.jsonl
```

| Part | What it does |
|---|---|
| Ledger | each agent appends events (agent, action, time, case) to a hash chain; edits, removals and reordering are caught |
| Silent logs | heartbeats show when an agent wrote nothing for longer than expected |
| Clocks | offsets between agents from messages both logged (send and receive), then events are put on one clock |
| Duties | a small JSON file: when X happens, Y by agent Z must follow for the same case within a time |
| Three answers | done, skipped, or cannot tell because the required log was silent, with the probability it was skipped (the study's informative-missingness model) and the cheapest next step: ask for the log again |
| Import and care | OpenTelemetry spans; masking of emails, phones, NI numbers and CNICs; retention with a seal tying the shorter log to the old one |
| Outputs | Markdown report (with a note on EU AI Act record-keeping), HTML dashboard, JSON results |

A Roman Urdu guide is in [docs/urdu.md](docs/urdu.md); a `Dockerfile` runs the commands.

## Easy start (no terminal needed)

1. Download this repository (green **Code** button → **Download ZIP**) and unzip it, or clone it.
2. On a Mac, double-click **`start.command`** (the first time, right-click → Open, because it was downloaded).
   On Windows or Linux, run `python ui.py`.
3. A page opens in your browser. Press **Run** to repeat the whole study; its tables and charts appear on the
   page. It runs in a fresh copy, so the published `outputs/` are never changed.

## Key findings

1. **When missing logs hide the gap, the usual statistical assumption fails badly.** Suppose an agent that skipped
   its duty loses log fields three times as often (missing not at random).
   - An auditor that assumes missingness is random, with parameters estimated by EM, underestimates how often duties
     are skipped. At 30% field omission it concludes almost no duty is ever skipped (estimated gap rate 0.3–1.4%
     against about 35%) and catches 0.1% of gaps.
   - Even an auditor told the true rates, but assuming random missingness, catches only 67% in that setting.
2. **Modelling informative missingness fixes it without labels.** The same EM, with separate missing rates for roles
   that did and skipped their duty, recovers the 3× ratio (estimates 3.1–3.4). At 30% omission and 10% outages it
   catches 98.8% of gaps at a weighted cost of 68, against 175 for the best simple rule ("missing = not done").
3. **Re-collecting uncertain logs beats forcing a verdict.** The auditor can ask the agents to re-send their logs for
   episodes it cannot settle (cost 0.5, against 1 for a false alarm and 5 for a missed gap). That cuts the cost in
   17 of the 18 settings. The exception is 30% omission with informative missingness and no outages, where it costs
   48.5 against 47.2.
   - Missing at random, 15% omission, 25% outages: cost falls from 115 to 81, and 31% of episodes are re-collected.
4. **Simple rules stay on the wrong side of the trade-off.**
   - At 15% omission, judging only complete logs misses 43–51% of the skipped duties when missingness is random, and
     83–86% when it is informative.
   - Counting missing fields as "not done" finds nearly all of them, but flags 16–74% of clean episodes, depending
     on the setting.

## Setup

- **Agents:** three roles (planner, executor, verifier). In 35% of episodes exactly one role skips its required duty.
  This is the responsibility gap to find.
- **Logs:** each role writes 3 fields about its duty ("done" or "not done"). Each field is correct with probability
  0.9.
- **Missing evidence:**
  - *independent omission:* each field is lost on its own (5%, 15% or 30%)
  - *shared outage:* the log store used by the executor and the verifier fails, and all six of their fields are lost
    together (0%, 10% or 25% of episodes)
  - *informative missingness:* with `mnar = 3`, a role that skipped its duty loses each field three times as often
- **Auditor rules:**
  - `strict_complete`: judges a role only when all three of its fields are present (majority "not done" = gap)
  - `optimistic_missing` / `pessimistic_missing`: a missing field counts as "done" / "not done"
  - `probability_oracle`: posterior probability of a gap with the true accuracy and gap rate, assuming random
    missingness
  - `probability_em`: the same posterior with parameters estimated by EM from unlabelled training episodes, assuming
    random missingness
  - `probability_em_mnar`: EM with separate missing rates for roles that did and skipped their duty
  - `em_mnar_with_recollect`: chooses the cheapest of flag, clear or re-collect the logs, from the
    `probability_em_mnar` posterior
- **Decision:** every probability rule flags at p ≥ 1/6, the cost-optimal threshold for costs 5 (missed gap) and
  1 (false alarm). No labels are used to tune anything.
- **Outages:** when every field of the shared store is missing, those fields are treated as no evidence either way.
- **Data:** EM is fitted on training seeds 11, 22 and 33 (300 episodes each). Every rule is scored on test seeds 44,
  55, 66, 77 and 88 (400 episodes each).

## Run

```bash
python3 -m unittest discover -s tests -v
python3 run_experiment.py
python3 make_chart.py        # optional, needs matplotlib
```

Outputs in `outputs/`:
- `results_summary.md` and `summary.json`: all 18 settings × 7 rules, mean and range over the 5 test seeds
- `metrics_by_seed.csv`
- `fitted_parameters.json`: what EM estimated in every setting
- `synthetic_test_dataset.csv` and `dataset_card.md`

Fixed seeds, so every run gives the same files.

## Results

Weighted cost per 400 test episodes, 15% field omission (mean of 5 seeds; full table in
`outputs/results_summary.md`):

| Missingness | Shared outage | missing = done | missing = not done | EM, random | EM, informative | EM + re-collect |
|---|---:|---:|---:|---:|---:|---:|
| random | 0% | 110.6 | 98.8 | 74.0 | 74.0 | **51.5** |
| random | 25% | 199.4 | 136.6 | 113.6 | 114.8 | **81.2** |
| informative (3×) | 0% | 362.6 | 95.8 | 130.2 | 76.4 | **63.8** |
| informative (3×) | 25% | 415.4 | 135.6 | 153.4 | 119.8 | **90.7** |

![Weighted cost by outage rate](outputs/cost_by_outage.png)

How well EM recovers the missing-rate ratio from unlabelled episodes (true ratio 3):

![EM recovers informative missingness](outputs/em_recovers_missingness.png)

Article (v0.2 results): [When AI agents' logs went missing together, every audit rule either missed gaps or raised
false alarms](https://masmatixinnovations.co.uk/insights/correlated-audit-ledger.html)

## Limitations

- Simulated agents and logs, not real agent traces. The field accuracy (0.9), the gap rate (35%) and the costs are
  choices of this benchmark.
- EM assumes the model family is right: one skipped role at most, and fields that are independent given the state.
  Real logs break both.
- Re-collection is assumed to settle an episode. Real re-collection can fail, and it can be gamed by an agent that
  rewrites its log.

## Changes

- v0.3.0:
  - added informative (not-at-random) missingness
  - added EM-estimated auditors with and without a missingness model, which removes the old oracle assumption
  - added a flag, clear or re-collect decision
  - added the label-free cost-optimal threshold
  - added CI and 16 tests
- v0.2.0: rebuilt the simulator with three agent roles, per-field logs and shared outages that remove two agents
  together; five test seeds with ranges.

## Datasets, models and demos

- Audit logs (Kaggle): <https://www.kaggle.com/datasets/muzammalhussain11/multi-agent-audit-logs-with-missing-evidence>
- Audit logs (Hugging Face): <https://huggingface.co/datasets/MHkhan50/correlated-audit-ledger>

## License

Code: MIT. Synthetic data and figures: CC BY 4.0. See `LICENSE` and `CITATION.cff`.

## Authors

**Muzammal Hussain**

Software engineer, data scientist and AI researcher based in Glasgow, United Kingdom (ORCID: [0009-0001-2570-5686](https://orcid.org/0009-0001-2570-5686)).
