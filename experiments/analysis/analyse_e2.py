"""
E2 figures and tables.

Usage: python analyse_e2.py [--refresh]
Reads runs/e2-surf and runs/e2-marconi; writes results/e2_vs_single.pdf, e2_turned_away.pdf, tab_e2.csv, e2_derived.csv.
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

import metrics as m
import plot_style as ps

RESULTS = m.EXPERIMENTS / "results"
WORKLOADS = [("surf", "SURF", "-", "o"), ("marconi", "Marconi", "--", "s")]  # key, label, line, marker
POLICIES = {"p0": "p0-random-s1", "p1": "p1", "p2": "p2"}


def derive(d: pd.DataFrame, workload: str) -> pd.DataFrame:
    single = d[d.set == "single"].set_index("zones").above_idle_carbon_kg
    multi = d[d.set == "multi"]
    rows = []
    for combo, g in multi.groupby("combo_id"):
        by = g.set_index("policy")
        kg = {k: float(by.above_idle_carbon_kg[p]) for k, p in POLICIES.items()}
        p0 = kg["p0"]
        oracle = float(by.oracle_kg[POLICIES["p0"]])
        zones = g.zones.iloc[0]
        best_zone = min(zones.split("+"), key=lambda z: single[z])
        r = {"workload": workload, "combo_id": combo, "draw": int(g.draw.iloc[0]), "n": int(g.n.iloc[0]), "zones": zones,
             "hosts_per_region": int(g.hosts_per_dc.iloc[0]), "has_near_zero": m.has_near_zero(zones),
             **kg, "best_single_zone": best_zone, "best_single": float(single[best_zone]), "oracle": oracle}
        for x in ("p1", "p2", "best_single", "oracle"):
            r[f"saving_{x}"] = 100 * (p0 - r[x]) / p0
        for x in ("p1", "p2", "best_single"):
            r[f"captured_{x}"] = 100 * (p0 - r[x]) / (p0 - oracle)
        r["best_single_wins"] = r["best_single"] < r["p2"]
        r["oracle_minus_best_pp"] = r["saving_oracle"] - r["saving_best_single"]
        r["p2_over_p1_pct"] = 100 * (r["p1"] - r["p2"]) / r["p1"]
        r["p1_turned_away_pct"] = float(by.turned_away_pct["p1"])
        r["p1_turned_away_taskhours_pct"] = float(by.turned_away_taskhours_pct["p1"])
        r["p2_decision_us"] = float(by.decision_us["p2"])
        r["p2_search_us"] = float(by.search_us["p2"])
        r["p2_decision_search_us"] = r["p2_decision_us"] + r["p2_search_us"]
        r["p1_decision_us"] = float(by.decision_us["p1"])
        for k, p in POLICIES.items():
            r[f"{k}_waited_pct"] = float(by.waited_pct[p])
            r[f"{k}_delay_mean_min"] = float(by.delay_mean_min[p])
        waited = [int(by.tasks_waited[p]) for p in POLICIES.values()]
        delays = [float(by.delay_mean_min[p]) for p in POLICIES.values()]
        r["waits_identical"] = len(set(waited)) == 1 and bool(np.allclose(delays, delays[0], rtol=1e-9, atol=1e-9))
        p0_total, p2_total = (float(by.total_carbon_kg[POLICIES[k]]) for k in ("p0", "p2"))
        r["p2_idle_share_pct"] = 100 * float(by.idle_carbon_kg["p2"]) / p2_total
        r["p2_total_saving_pct"] = 100 * (p0_total - p2_total) / p0_total
        rows.append(r)
    return pd.DataFrame(rows).sort_values(["n", "draw"], ignore_index=True)


def fig_vs_single(plt, data: dict) -> None:
    """N on evenly spaced positions, labels at the right end instead of a legend."""
    fig, ax = plt.subplots(figsize=(ps.COLUMN_WIDTH, 2.0))
    for key, name, ls, mk in WORKLOADS:
        g = data[key].groupby("n")
        ns = list(g.groups)
        xn = np.arange(len(ns))
        for col, colr in (("captured_best_single", ps.REFERENCE), ("captured_p2", ps.COLOR["p2"])):
            ax.fill_between(xn, g[col].quantile(.25), g[col].quantile(.75), color=colr, alpha=0.12, lw=0)
            ax.plot(xn, g[col].median(), color=colr, ls=ls, marker=mk, markersize=3.2, lw=1.4)
        ax.text(len(ns) - 0.85, g.captured_p2.median().iloc[-1], f"shifting,\n{name}", color=ps.COLOR["p2"],
                fontsize=6.5, va="center")
    ax.text(len(ns) - 0.85, 100, "best single\nsite, both", color=ps.REFERENCE, fontsize=6.5, va="center")
    ax.set_xticks(xn, [str(n) for n in ns])
    ax.set_xlim(-0.3, len(ns) + 0.6)
    ax.set_xlabel("number of regions N")
    ax.set_ylim(0, 108)
    ax.set_yticks([0, 20, 40, 60, 80, 100], ["0", "20", "40", "60", "80", "100\n(oracle)"])
    ax.set_ylabel("share of the oracle's\nsaving captured (%)")
    ps.save(fig, RESULTS / "e2_vs_single.pdf")


def fig_turned_away(plt, data: dict) -> None:
    """Median and range over the draws."""
    fig, ax = plt.subplots(figsize=(ps.COLUMN_WIDTH, 2.2))
    for (key, name, _, mk), colr in zip(WORKLOADS, (ps.COLOR["p1"], ps.COLOR["p2"])):
        g = data[key].groupby("n").p1_turned_away_pct
        ns = list(g.groups)
        xn = np.arange(len(ns))
        ax.fill_between(xn, g.min(), g.max(), color=colr, alpha=ps.BAND_ALPHA, lw=0)
        ax.plot(xn, g.median(), color=colr, marker=mk, label=f"P1, {name}")
    ax.set_xticks(xn, [str(n) for n in ns])
    ax.set_xlabel("number of regions N")
    ax.set_ylabel("tasks not placed in the\ncleanest region (%)")
    ax.set_ylim(0, 105)
    ax.legend(loc="lower right")
    ps.save(fig, RESULTS / "e2_turned_away.pdf")


def table(data: dict) -> None:
    ns = sorted(data["surf"].n.unique())
    rows = []  # (workload, metric, {n: value}, format)
    first = data["surf"]
    rows.append(("", "Draws with a near-zero region (%)",
                 {n: 100 * first.loc[first.n == n, "has_near_zero"].mean() for n in ns}, "{:.0f}"))
    spec = [("Hosts per region", "hosts_per_region", "{:.0f}"), ("P2 saving vs P0 (%)", "saving_p2", "{:.1f}"),
            ("Best single site saving vs P0 (%)", "saving_best_single", "{:.1f}"),
            ("P2 % of oracle captured", "captured_p2", "{:.1f}"), ("P1 turned away (%)", "p1_turned_away_pct", "{:.1f}"),
            ("P2 decision time (µs)", "p2_decision_us", "{:.2f}")]
    for key, name, _, _ in WORKLOADS:
        d = data[key]
        for label, col, fmt in spec:
            rows.append((name, label, {n: float(d.loc[d.n == n, col].median()) for n in ns}, fmt))
        rows.append((name, "P2 decision + search time (µs), median (max)",
                     {n: (float(d.loc[d.n == n, "p2_decision_search_us"].median()),
                          float(d.loc[d.n == n, "p2_decision_search_us"].max())) for n in ns}, "pair"))

    out = []
    for name, label, vals, fmt in rows:
        if fmt == "pair":
            out.append({"workload": name, "metric": label.replace(", median (max)", ", median"), **{f"n{n}": vals[n][0] for n in ns}})
            out.append({"workload": name, "metric": label.replace(", median (max)", ", max"), **{f"n{n}": vals[n][1] for n in ns}})
        else:
            out.append({"workload": name or "both", "metric": label, **{f"n{n}": vals[n] for n in ns}})
    table = pd.DataFrame(out)
    table.to_csv(RESULTS / "tab_e2.csv", index=False, float_format="%.4g")


def main() -> None:
    parser = argparse.ArgumentParser(description="E2 analysis")
    parser.add_argument("--refresh", action="store_true", help="read every run's output again instead of the cache")
    args = parser.parse_args()
    RESULTS.mkdir(exist_ok=True)
    data = {key: derive(m.load(f"e2-{key}", args.refresh), key) for key, *_ in WORKLOADS}
    pd.concat(data.values(), ignore_index=True).to_csv(RESULTS / "e2_derived.csv", index=False, float_format="%.6g")
    table(data)
    plt = ps.figure_setup()
    fig_vs_single(plt, data)
    fig_turned_away(plt, data)
    print(f"written to {RESULTS}: e2_vs_single.pdf, e2_turned_away.pdf, tab_e2.csv, e2_derived.csv")


if __name__ == "__main__":
    main()
