"""Synthetic benchmark: can an auditor find a skipped duty when multi-agent logs go missing?

Each episode has three agent roles (planner, executor, verifier). In a gap episode exactly one role
skipped its required duty. Every role writes three log fields about its duty; each field is right with
probability FIELD_ACCURACY. Fields then go missing in two ways:

* independent omission: each field is lost on its own with probability ``missing_rate``;
* shared outage: with probability ``outage_rate`` the log store shared by the executor and the verifier
  fails, and all six of their fields are lost together (a correlated failure).

With ``mnar > 1`` the missingness is not at random: a role that skipped its duty loses each field ``mnar`` times as
often as a role that did it (an agent whose log would show the gap is more likely to have no log).

Auditors can use the simulator's true parameters (an oracle) or parameters estimated by EM from unlabelled episodes
(``fit_em``), with or without a model of informative missingness.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

ROLES: Tuple[str, ...] = ("planner", "executor", "verifier")
SHARED_STORE: Tuple[str, ...] = ("executor", "verifier")
FIELDS_PER_ROLE = 3
GAP_RATE = 0.35
FIELD_ACCURACY = 0.9
COST_FN = 5
COST_FP = 1

# A field is True ("duty done"), False ("duty not done") or None (missing).
Field = Optional[bool]


@dataclass(frozen=True)
class Episode:
    true_gap: int
    skipped_role: Optional[str]
    outage: bool
    logs: Dict[str, Tuple[Field, ...]]

    def missing_fields(self) -> int:
        return sum(v is None for fields in self.logs.values() for v in fields)


def make_episode(seed: int, missing_rate: float, outage_rate: float, mnar: float = 1.0) -> Episode:
    """One reproducible synthetic episode. Not real agent data."""
    rng = random.Random(seed)
    true_gap = int(rng.random() < GAP_RATE)
    skipped = rng.choice(ROLES) if true_gap else None
    outage = rng.random() < outage_rate
    logs: Dict[str, Tuple[Field, ...]] = {}
    for role in ROLES:
        done = role != skipped
        fields: List[Field] = []
        for _ in range(FIELDS_PER_ROLE):
            reported = done if rng.random() < FIELD_ACCURACY else not done
            lost = rng.random() < (min(1.0, missing_rate * mnar) if not done else missing_rate)
            fields.append(None if lost or (outage and role in SHARED_STORE) else reported)
        logs[role] = tuple(fields)
    return Episode(true_gap, skipped, outage, logs)


@dataclass(frozen=True)
class Params:
    """Field model: accuracy of a logged field, gap rate, and the chance a field is missing for a role that did
    (``m_done``) or skipped (``m_skip``) its duty. Equal missing rates mean missingness carries no evidence."""

    accuracy: float = FIELD_ACCURACY
    gap_rate: float = GAP_RATE
    m_done: float = 0.1
    m_skip: float = 0.1


ORACLE = Params()


def outage_fields_lost(ep: Episode) -> bool:
    """Every field of the shared store is missing: treat it as an outage, which says nothing about duties."""
    return all(v is None for r in SHARED_STORE for v in ep.logs[r])


def _role_lik(fields: Sequence[Field], skipped: bool, p: Params, skip_missing: bool) -> float:
    a = p.accuracy
    m = p.m_skip if skipped else p.m_done
    lik = 1.0
    for v in fields:
        if v is None:
            lik *= 1.0 if skip_missing else m
        else:
            correct = (v is False) if skipped else (v is True)
            lik *= (a if correct else 1 - a) * (1.0 if skip_missing else 1 - m)
    return lik


def state_posteriors(ep: Episode, p: Params) -> List[float]:
    """Posterior over [no gap, planner skipped, executor skipped, verifier skipped]."""
    out_lost = outage_fields_lost(ep)
    liks = []
    for z in (None,) + ROLES:
        lik = 1 - p.gap_rate if z is None else p.gap_rate / len(ROLES)
        for r in ROLES:
            skip_missing = out_lost and r in SHARED_STORE
            lik *= _role_lik(ep.logs[r], r == z, p, skip_missing)
        liks.append(lik)
    s = sum(liks)
    return [x / s for x in liks]


def gap_probability_model(ep: Episode, p: Params) -> float:
    return 1 - state_posteriors(ep, p)[0]


def fit_em(eps: Sequence[Episode], mnar_aware: bool, iters: int = 200, tol: float = 1e-7) -> Params:
    """Estimate the field model from unlabelled episodes by expectation-maximisation.

    Hidden state per episode: which role (if any) skipped. Fields of the shared store are ignored in episodes where
    all of them are missing (an outage). With ``mnar_aware=False`` the two missing rates are tied.
    """
    p = Params(accuracy=0.8, gap_rate=0.3, m_done=0.1, m_skip=0.1)
    for _ in range(iters):
        g = n_corr = n_obs = md_miss = md_tot = ms_miss = ms_tot = 0.0
        for ep in eps:
            post = state_posteriors(ep, p)
            g += 1 - post[0]
            out_lost = outage_fields_lost(ep)
            for zi, z in enumerate((None,) + ROLES):
                w = post[zi]
                for r in ROLES:
                    if out_lost and r in SHARED_STORE:
                        continue
                    skipped = r == z
                    for v in ep.logs[r]:
                        if skipped:
                            ms_tot += w
                        else:
                            md_tot += w
                        if v is None:
                            if skipped:
                                ms_miss += w
                            else:
                                md_miss += w
                            continue
                        n_obs += w
                        n_corr += w * ((v is False) if skipped else (v is True))
        m_done, m_skip = md_miss / md_tot, ms_miss / ms_tot if ms_tot else md_miss / md_tot
        if not mnar_aware:
            m_done = m_skip = (md_miss + ms_miss) / (md_tot + ms_tot)
        new = Params(accuracy=min(n_corr / n_obs, 0.999), gap_rate=g / len(eps), m_done=max(m_done, 1e-4),
                     m_skip=max(m_skip, 1e-4))
        if max(abs(new.accuracy - p.accuracy), abs(new.gap_rate - p.gap_rate), abs(new.m_done - p.m_done),
               abs(new.m_skip - p.m_skip)) < tol:
            return new
        p = new
    return p


def gap_probability(ep: Episode) -> float:
    """Chance that some role skipped its duty, given only the fields that were logged.

    Exact under the simulator's own assumptions; a missing field carries no evidence either way.
    """
    prior = GAP_RATE / len(ROLES)
    lr = FIELD_ACCURACY / (1 - FIELD_ACCURACY)
    weights = {}
    for role in ROLES:
        not_done = sum(v is False for v in ep.logs[role])
        done = sum(v is True for v in ep.logs[role])
        weights[role] = prior * lr ** (not_done - done)
    no_gap = 1 - GAP_RATE
    # Fields of a role that did its duty look the same whether or not another role skipped,
    # so the ratio for "role r skipped" against "no gap" is prior * lr^(not_done - done) / no_gap.
    total = sum(weights.values())
    return total / (total + no_gap)


def _majority_not_done(fields: Sequence[Field], missing_as: Optional[bool]) -> Optional[bool]:
    """True if most of the role's fields say "not done"; None if the rule refuses to judge."""
    values = [missing_as if v is None else v for v in fields]
    if any(v is None for v in values):
        return None
    return sum(v is False for v in values) * 2 > len(values)


BAYES_THRESHOLD = COST_FP / (COST_FP + COST_FN)  # flag when p >= 1/6: the cost-optimal rule, no labels needed
RECOLLECT_COST = 0.5  # cost of asking the agents to re-send their logs, which then settles the episode


def decide_with_recollect(p: float) -> str:
    """Cheapest of: flag (expected cost (1-p)*COST_FP), clear (p*COST_FN) or re-collect logs (RECOLLECT_COST)."""
    costs = {"flag": (1 - p) * COST_FP, "clear": p * COST_FN, "recollect": RECOLLECT_COST}
    return min(costs, key=costs.get)


def predict(ep: Episode, rule: str, threshold: float = 0.5) -> int:
    """1 = report a responsibility gap.

    strict_complete     only judges a role whose three fields are all present
    optimistic_missing  a missing field counts as "duty done"
    pessimistic_missing a missing field counts as "duty not done"
    probability         gap_probability(ep) >= threshold (threshold chosen on training seeds)
    """
    if rule == "probability":
        return int(gap_probability(ep) >= threshold)
    missing_as = {"strict_complete": None, "optimistic_missing": True, "pessimistic_missing": False}
    if rule not in missing_as:
        raise ValueError("unknown rule: %s" % rule)
    verdicts = [_majority_not_done(ep.logs[r], missing_as[rule]) for r in ROLES]
    return int(any(v is True for v in verdicts))


def metrics(labels: Sequence[int], preds: Sequence[int]) -> Dict[str, float]:
    tp = sum(y == 1 and p == 1 for y, p in zip(labels, preds))
    fp = sum(y == 0 and p == 1 for y, p in zip(labels, preds))
    fn = sum(y == 1 and p == 0 for y, p in zip(labels, preds))
    tn = sum(y == 0 and p == 0 for y, p in zip(labels, preds))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "fpr": fp / (fp + tn) if fp + tn else 0.0,
            "weighted_cost": COST_FN * fn + COST_FP * fp, "tp": tp, "fp": fp, "fn": fn, "tn": tn}
