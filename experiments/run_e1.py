"""
Run E1: P0 (seeds 1-3), P1 and P2 on the combinations in inputs/e1_combinations.csv.

Usage: python run_e1.py [--only RANGE] [--heap-gb N] [--timeout-min N] [--write-only] ...   (see --help)
Writes runs/e1/.
"""
from __future__ import annotations

import argparse

import pandas as pd

from opendc import INPUTS, P1, P2, SURF_HOST, Batch, add_run_args, p0

HOSTS_PER_DC = 69
POLICIES = {"p0-random-s1": p0(1), "p0-random-s2": p0(2), "p0-random-s3": p0(3), "p1": P1, "p2": P2}
FEATURES = ["spread", "potential", "dominance", "correlation", "cleanest_zone", "cluster"]


def write(batch: Batch) -> pd.DataFrame:
    rows = []
    for c in pd.read_csv(INPUTS / "e1_combinations.csv").itertuples():
        zones = c.zones.split("+")
        topology = batch.write_topology(c.combo_id, zones, SURF_HOST, HOSTS_PER_DC)
        for policy, picker in POLICIES.items():
            run = f"{c.combo_id}__{policy}"
            batch.write_experiment(run, topology, "surf", picker)
            rows.append({"run": run, "combo_id": c.combo_id, "zones": c.zones, "n": len(zones), "hosts_per_dc": HOSTS_PER_DC,
                         "total_hosts": HOSTS_PER_DC * len(zones), "policy": policy, "picker": picker["type"],
                         "seed": picker.get("seed", ""), **{f: getattr(c, f) for f in FEATURES}})
    return batch.write_index(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run E1: P0, P1 and P2 on the 30 combinations, full SURF.")
    add_run_args(parser, heap_gb=4, timeout_min=20)
    args = parser.parse_args()

    batch = Batch("e1")
    index = write(batch)
    runs = index.run.tolist() if not args.only else [r for r in index.run if r in args.only.split(",")]
    if not args.write_only:
        batch.run_all(runs, args)


if __name__ == "__main__":
    main()
