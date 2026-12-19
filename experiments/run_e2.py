"""
Run E2: P0, P1 and P2 on the combinations in inputs/e2_combinations.csv, plus the single-zone runs.

Usage: python run_e2.py --workload surf|marconi [--draws RANGE] [--n LIST] [--only RANGE] ...   (see --help)
Writes runs/e2-surf/ or runs/e2-marconi/.
"""
from __future__ import annotations

import argparse

import pandas as pd

from opendc import INPUTS, MARCONI_HOST, P1, P2, SURF_HOST, Batch, add_run_args, p0, parse_range

SETTINGS = {
    "surf": {"host": SURF_HOST, "total_hosts": 277, "heap_gb": 4, "timeout_min": 20},
    "marconi": {"host": MARCONI_HOST, "total_hosts": 980, "heap_gb": 6, "timeout_min": 60},
}
POLICIES = {"p0-random-s1": p0(1), "p1": P1, "p2": P2}
FEATURES = ["spread", "potential", "dominance", "correlation", "cleanest_zone", "duplicate_of"]


def write(batch: Batch, workload: str, total_hosts: int) -> pd.DataFrame:
    host = SETTINGS[workload]["host"]
    rows = []
    for z in pd.read_csv(INPUTS / "zones.csv").zone:
        topology = batch.write_topology(f"single_{z}", [z], host, total_hosts)
        run = f"single_{z}__p0"
        batch.write_experiment(run, topology, workload, p0(1))
        rows.append({"run": run, "set": "single", "combo_id": f"single_{z}", "draw": "", "n": 1, "zones": z,
                     "hosts_per_dc": total_hosts, "total_hosts": total_hosts, "policy": "p0", "picker": "randomOrder",
                     "seed": 1})
    combos = pd.read_csv(INPUTS / "e2_combinations.csv", keep_default_na=False)
    for c in combos.sort_values(["draw", "n"]).itertuples():
        zones = c.zones.split("+")
        per_dc = -(-total_hosts // c.n)
        topology = batch.write_topology(c.combo_id, zones, host, per_dc)
        for policy, picker in POLICIES.items():
            run = f"{c.combo_id}__{policy}"
            batch.write_experiment(run, topology, workload, picker)
            rows.append({"run": run, "set": "multi", "combo_id": c.combo_id, "draw": c.draw, "n": c.n, "zones": c.zones,
                         "hosts_per_dc": per_dc, "total_hosts": per_dc * c.n, "policy": policy, "picker": picker["type"],
                         "seed": picker.get("seed", ""), **{f: getattr(c, f) for f in FEATURES}})
    return batch.write_index(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run E2: savings against the number of regions, on SURF or Marconi.")
    parser.add_argument("--workload", choices=list(SETTINGS), required=True)
    parser.add_argument("--set", choices=["all", "single", "multi"], default="all")
    parser.add_argument("--draws", help="draws to run, e.g. 1-10 or 1,3,7 (multi runs only)")
    parser.add_argument("--n", help="N values to run, e.g. 2,24 (multi runs only)")
    parser.add_argument("--total-hosts", type=int, help="hosts in all, split as ceil(total / N); default 277 on SURF, 980 on Marconi")
    add_run_args(parser, heap_gb=None, timeout_min=None)
    args = parser.parse_args()
    defaults = SETTINGS[args.workload]
    args.heap_gb = args.heap_gb or defaults["heap_gb"]  # SURF 4, Marconi 6
    args.timeout_min = args.timeout_min or defaults["timeout_min"]  # SURF 20, Marconi 60

    batch = Batch(f"e2-{args.workload}")
    index = write(batch, args.workload, args.total_hosts or defaults["total_hosts"])
    todo = index if args.set == "all" else index[index.set == args.set]
    multi = todo.set == "multi"
    if draws := parse_range(args.draws):
        todo = todo[~multi | todo.draw.isin(draws)]
        multi = todo.set == "multi"
    if sizes := parse_range(args.n):
        todo = todo[~multi | todo.n.isin(sizes)]
    if args.only:
        todo = todo[todo.run.isin(args.only.split(","))]
    if not args.write_only:
        batch.run_all(todo.run.tolist(), args)


if __name__ == "__main__":
    main()
