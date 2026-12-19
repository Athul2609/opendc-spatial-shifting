"""
E3 figure and table.

Usage: python analyse_e3.py [--refresh]
Reads runs/e1 and runs/e3; writes results/e3_noise.pdf, tab_e3.csv, e3_derived.csv.
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

import metrics as m
import plot_style as ps

RESULTS = m.EXPERIMENTS / "results"


def derive(e1: pd.DataFrame, e3: pd.DataFrame) -> pd.DataFrame:
    kg = e1.set_index("run").above_idle_carbon_kg
    noisy = e3.set_index("combo_id").above_idle_carbon_kg
    rows = []
    for combo, zones in e1.groupby("combo_id").zones.first().items():
        if combo not in noisy:
            continue
        p0 = float(np.mean([kg[f"{combo}__p0-random-s{s}"] for s in (1, 2, 3)]))
        p1, p2, p2n = float(kg[f"{combo}__p1"]), float(kg[f"{combo}__p2"]), float(noisy[combo])
        r = {"combo_id": combo, "zones": zones, "p0_kg": p0, "p1_kg": p1, "p2_kg": p2, "p2_noise_kg": p2n,
             "saving_p2_pct": 100 * (p0 - p2) / p0, "saving_p2_noise_pct": 100 * (p0 - p2n) / p0}
        r["saving_lost_pct"] = 100 * (r["saving_p2_pct"] - r["saving_p2_noise_pct"]) / r["saving_p2_pct"]
        r["carbon_increase_pct"] = 100 * (p2n - p2) / p2
        r["p2_over_p1_pct"] = 100 * (p1 - p2) / p1
        r["p2_noise_over_p1_pct"] = 100 * (p1 - p2n) / p1
        r["noise_worse_than_p1"] = p2n > p1
        rows.append(r)
    return pd.DataFrame(rows).sort_values("p2_over_p1_pct", ignore_index=True)


def figure(plt, d: pd.DataFrame) -> None:
    x = np.arange(len(d))
    fig, ax = plt.subplots(figsize=(ps.COLUMN_WIDTH, 2.2))
    ax.axhline(0, color=ps.REFERENCE, lw=0.9)
    ax.vlines(x, d.p2_over_p1_pct, d.p2_noise_over_p1_pct, color=ps.FADED, lw=0.8)
    ax.scatter(x, d.p2_over_p1_pct, s=14, color=ps.COLOR["p2"], label="P2 without noise", zorder=3)
    ax.scatter(x, d.p2_noise_over_p1_pct, s=18, facecolors="white", edgecolors=ps.COLOR["p2"], linewidths=1.2,
               label="P2 with noise", zorder=3)
    ax.text(len(d) - 1, -1.45, "below 0: P1 is better", ha="right", fontsize=6.5, color=ps.INK_2)
    ax.set_xticks([])
    ax.set_xlabel("E1 region sets (sorted by P2's gain without noise)")
    ax.set_ylabel("P2's extra saving over P1 (%)")
    ax.legend(loc="upper left")
    ps.save(fig, RESULTS / "e3_noise.pdf")


def table(d: pd.DataFrame) -> None:
    cols = ["combo_id", "zones", "p1_kg", "p2_kg", "p2_noise_kg", "p2_over_p1_pct", "p2_noise_over_p1_pct"]
    d[cols].to_csv(RESULTS / "tab_e3.csv", index=False, float_format="%.6g")


def main() -> None:
    parser = argparse.ArgumentParser(description="E3 analysis")
    parser.add_argument("--refresh", action="store_true", help="read every run's output again instead of the cache")
    args = parser.parse_args()
    RESULTS.mkdir(exist_ok=True)
    d = derive(m.load("e1", args.refresh), m.load("e3", args.refresh))
    d.to_csv(RESULTS / "e3_derived.csv", index=False, float_format="%.6g")
    table(d)
    figure(ps.figure_setup(), d)
    print(f"written to {RESULTS}: e3_noise.pdf, tab_e3.csv, e3_derived.csv")


if __name__ == "__main__":
    main()
