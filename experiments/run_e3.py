"""
Run E3: P2 with placement noise on the combinations in inputs/e1_combinations.csv.

Usage: python run_e3.py [--only RANGE] [--write-only] ...   (see --help)
Writes runs/e3/.
"""
from __future__ import annotations

import argparse

import pandas as pd

from opendc import INPUTS, P2, SURF_HOST, Batch, add_run_args

HOSTS_PER_DC = 69
NOISE = {"durationSigma": 0.5, "forecastError": 0.10, "seed": 42}
P2_NOISE = {**P2, "noise": NOISE}


def write(batch: Batch) -> pd.DataFrame:
    rows = []
    for c in pd.read_csv(INPUTS / "e1_combinations.csv").itertuples():
        zones = c.zones.split("+")
        topology = batch.write_topology(c.combo_id, zones, SURF_HOST, HOSTS_PER_DC)
        run = f"{c.combo_id}__p2-noise"
        batch.write_experiment(run, topology, "surf", P2_NOISE)
        rows.append({"run": run, "combo_id": c.combo_id, "zones": c.zones, "n": len(zones), "hosts_per_dc": HOSTS_PER_DC,
                     "total_hosts": HOSTS_PER_DC * len(zones), "policy": "p2-noise", "picker": "durationCarbon",
                     "duration_sigma": NOISE["durationSigma"], "forecast_error": NOISE["forecastError"],
                     "noise_seed": NOISE["seed"]})
    return batch.write_index(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run E3: P2 with prediction noise on the 30 E1 combinations, full SURF.")
    add_run_args(parser, heap_gb=4, timeout_min=20)
    args = parser.parse_args()

    batch = Batch("e3")
    index = write(batch)
    runs = index.run.tolist() if not args.only else [r for r in index.run if r in args.only.split(",")]
    if not args.write_only:
        batch.run_all(runs, args)


if __name__ == "__main__":
    main()
