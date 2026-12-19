"""
E1 figures and tables.

Usage: python analyse_e1.py [--refresh]
Reads runs/e1 and runs/e2-surf; writes results/e1_per_set.pdf, tab_e1.csv, e1_derived.csv.
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

import metrics as m
import plot_style as ps

RESULTS = m.EXPERIMENTS / "results"
ROWS = [("p1", "P1 greedy"), ("p2", "P2 duration-aware"), ("best_single", "Best single site"), ("oracle", "Oracle (no capacity limit)")]
FEATURES = ["spread", "potential", "dominance", "correlation"]


def derive(e1: pd.DataFrame, e2: pd.DataFrame) -> pd.DataFrame:
    kg = e1.set_index("run").above_idle_carbon_kg
    single = e2[e2.set == "single"].set_index("zones").above_idle_carbon_kg
    oracle = e1.set_index("run").oracle_kg
    rows = []
    for combo, g in e1.groupby("combo_id"):
        zones = g.zones.iloc[0].split("+")
        seeds = np.array([kg[f"{combo}__p0-random-s{s}"] for s in (1, 2, 3)], dtype=float)
        best_zone = min(zones, key=lambda z: single[z])
        r = {"combo_id": combo, "zones": g.zones.iloc[0], **{f: float(g[f].iloc[0]) for f in FEATURES},
             "p0_s1": seeds[0], "p0_s2": seeds[1], "p0_s3": seeds[2], "p0": float(seeds.mean()),
             "p0_seed_cv": float(100 * seeds.std(ddof=1) / seeds.mean()),
             "p1": float(kg[f"{combo}__p1"]), "p2": float(kg[f"{combo}__p2"]),
             "best_single_zone": best_zone, "best_single": float(single[best_zone]),
             "oracle": float(oracle[f"{combo}__p0-random-s1"])}
        for x, _ in ROWS:
            r[f"saving_{x}"] = 100 * (r["p0"] - r[x]) / r["p0"]
            r[f"captured_{x}"] = 100 * (r["p0"] - r[x]) / (r["p0"] - r["oracle"])
        r["p2_over_p1_kg"] = r["p1"] - r["p2"]
        r["p2_over_p1_pct"] = 100 * r["p2_over_p1_kg"] / r["p1"]
        r["best_single_beats_p2"] = r["best_single"] < r["p2"]
        rows.append(r)
    return pd.DataFrame(rows)


def cell(values, fmt: str) -> tuple[str, dict]:
    q25, q50, q75 = ps.quartiles(values)
    return f"{fmt.format(q50)} ({fmt.format(q25)} to {fmt.format(q75)})", {"median": q50, "q25": q25, "q75": q75}


def table(d: pd.DataFrame) -> None:
    rows = []
    for x, _ in ROWS:
        _, s = cell(d[f"saving_{x}"], "{:.1f}")
        _, c = cell(d[f"captured_{x}"], "{:.1f}") if x != "oracle" else ("", {"median": 100.0, "q25": 100.0, "q75": 100.0})
        _, p = cell(d.p2_over_p1_pct, "{:.2f}") if x == "p2" else ("", {})
        _, k = cell(d.p2_over_p1_kg, "{:,.0f}") if x == "p2" else ("", {})
        rows.append({"policy": x, **{f"saving_vs_p0_pct_{k_}": v for k_, v in s.items()},
                     **{f"oracle_captured_pct_{k_}": v for k_, v in c.items()},
                     **{f"p2_over_p1_pct_{k_}": v for k_, v in p.items()}, **{f"p2_over_p1_kg_{k_}": v for k_, v in k.items()}})
    table = pd.DataFrame(rows)
    table.to_csv(RESULTS / "tab_e1.csv", index=False, float_format="%.4g")


def figure(plt, d: pd.DataFrame) -> None:
    """One box per option, top to bottom best single site, P2, P1."""
    rows = [("captured_best_single", "Best single site", ps.REFERENCE), ("captured_p2", "P2 duration-aware", ps.COLOR["p2"]),
            ("captured_p1", "P1 greedy", ps.COLOR["p1"])]
    fig, ax = plt.subplots(figsize=(ps.COLUMN_WIDTH, 1.45))
    for i, (col, _, colr) in enumerate(rows):
        v = d[col].to_numpy()
        ax.boxplot([v], positions=[i], vert=False, widths=0.5, whis=(0, 100), patch_artist=True, showfliers=False,
                   boxprops=dict(facecolor=colr, edgecolor=colr, alpha=0.35), medianprops=dict(color=colr, lw=2.2),
                   whiskerprops=dict(color=colr, lw=1.1), capprops=dict(color=colr, lw=1.1))
        med = np.median(v)
        ax.text(med, i + 0.3, f"{med:.0f}%", ha="center", va="bottom", fontsize=6.5, color=colr, fontweight="bold")
    ax.set_yticks(range(len(rows)), [r[1] for r in rows])
    ax.set_ylim(-0.5, len(rows) - 0.1)
    ax.set_xlim(0, 103)
    ax.set_xticks([0, 20, 40, 60, 80, 100], ["0", "20", "40", "60", "80", "100\n(oracle)"])
    ax.set_xlabel("share of the oracle's saving captured (%)")
    ax.grid(True, axis="x")
    ax.grid(False, axis="y")
    ps.save(fig, RESULTS / "e1_per_set.pdf")


def main() -> None:
    parser = argparse.ArgumentParser(description="E1 analysis")
    parser.add_argument("--refresh", action="store_true", help="read every run's output again instead of the cache")
    args = parser.parse_args()
    RESULTS.mkdir(exist_ok=True)
    d = derive(m.load("e1", args.refresh), m.load("e2-surf", args.refresh))
    d.to_csv(RESULTS / "e1_derived.csv", index=False, float_format="%.6g")
    table(d)
    figure(ps.figure_setup(), d)
    print(f"written to {RESULTS}: e1_per_set.pdf, tab_e1.csv, e1_derived.csv")


if __name__ == "__main__":
    main()
