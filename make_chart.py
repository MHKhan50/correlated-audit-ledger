"""Draws the README figures from outputs/summary.json. Needs matplotlib (optional)."""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent
BLUE, YELLOW, RED, GREEN = "#1f4e9c", "#e8b100", "#c8102e", "#7bc96f"
STYLE = {
    "optimistic_missing": ("missing counts as done", YELLOW, "-"),
    "pessimistic_missing": ("missing counts as not done", RED, "--"),
    "probability_em": ("EM, assumes missing at random", BLUE, "--"),
    "probability_em_mnar": ("EM, models informative missingness", BLUE, "-"),
    "em_mnar_with_recollect": ("EM + re-collect uncertain logs", GREEN, "-"),
}


def main() -> None:
    s = json.loads((ROOT / "outputs" / "summary.json").read_text())
    outages = sorted({r["shared_outage_rate"] for r in s})
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.9), sharey=True)
    for ax, mnar, title in zip(axes, (1.0, 3.0), ("missing at random", "skipped duties lose fields 3x as often")):
        for rule, (lab, c, ls) in STYLE.items():
            ys = [next(r["weighted_cost"] for r in s if r["rule"] == rule and r["mnar"] == mnar
                       and r["missing_rate"] == 0.15 and r["shared_outage_rate"] == o) for o in outages]
            ax.plot([o * 100 for o in outages], ys, marker="o", lw=2, color=c, ls=ls, label=lab)
        ax.set_title(title, fontsize=10)
        ax.set_xlabel("episodes with a shared log outage (%)")
        ax.set_xticks([o * 100 for o in outages])
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_ylabel("weighted cost per 400 episodes (lower is better)")
    axes[1].legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(ROOT / "outputs" / "cost_by_outage.png", dpi=160)
    plt.close(fig)

    fitted = json.loads((ROOT / "outputs" / "fitted_parameters.json").read_text())
    fig, ax = plt.subplots(figsize=(5.6, 3.6))
    for mr, c in zip((0.05, 0.15, 0.30), (YELLOW, BLUE, RED)):
        keys = [f"mnar=3.0 missing={mr} outage={o}" for o in outages]
        est = [fitted[k]["probability_em_mnar"]["m_skip"] / fitted[k]["probability_em_mnar"]["m_done"] for k in keys]
        ax.plot([o * 100 for o in outages], est, marker="o", lw=2, color=c, label=f"{int(mr * 100)}% omission")
    ax.axhline(3.0, color=GREEN, ls="--", lw=1.5, label="true ratio (3x)")
    ax.set_xlabel("episodes with a shared log outage (%)")
    ax.set_ylabel("estimated missing-rate ratio, skipped / done")
    ax.set_ylim(0, 4)
    ax.legend(frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(ROOT / "outputs" / "em_recovers_missingness.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
