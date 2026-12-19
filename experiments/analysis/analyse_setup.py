"""
Workload and hardware table.

Usage: python analyse_setup.py [--refresh]
Reads ../Workloads and the single-zone runs of runs/e2-surf and runs/e2-marconi; writes results/tab_workloads.csv.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import metrics as m
from opendc import MARCONI_HOST, SURF_HOST, WORKLOADS

RESULTS = m.EXPERIMENTS / "results"
SPECS = [("surf", "SURF", "e2-surf", SURF_HOST), ("marconi", "Marconi", "e2-marconi", MARCONI_HOST)]
BATCHES = ["e2-surf", "e2-marconi"]


def concurrency(starts: np.ndarray, ends: np.ndarray) -> tuple[float, int]:
    """Mean (over the span from the first start to the last end) and peak number of intervals open at once."""
    times = np.concatenate([starts, ends]).astype(float)
    steps = np.concatenate([np.ones(len(starts)), -np.ones(len(ends))])
    order = np.lexsort((steps, times))  # at the same moment an end counts before a start
    span = float(ends.max() - starts.min())
    return float((ends - starts).sum() / span), int(np.cumsum(steps[order]).max())


def host_text(host: dict) -> tuple[str, str]:
    cpu = host["cpu"]
    value, unit = cpu["coreSpeed"].split()
    ghz = float(value) / (1 if unit.lower().startswith("g") else 1000)
    spec = f"{cpu['coreCount']} cores, {ghz:.1f} GHz" + (f" + {host['gpu']['count']} GPUs" if "gpu" in host else "")
    cpm = host["cpuPowerModel"]
    power = f"CPU {m.watts(cpm['idlePower']):.0f}-{m.watts(cpm['maxPower']):.0f} W"
    if "gpu" in host:
        gpm = host["gpuPowerModel"]
        power += f" + GPU {host['gpu']['count']} x {m.watts(gpm['idlePower']):.0f}-{m.watts(gpm['maxPower']):.0f} W"
    return spec, power


def workloads(runs: dict) -> None:
    cols = {}
    for key, name, batch, host in SPECS:
        trace = pd.read_parquet(m.EXPERIMENTS / WORKLOADS[key] / "tasks.parquet")
        submit = trace.submission_time.astype("int64").to_numpy()
        demand_mean, demand_peak = concurrency(submit, submit + trace.duration.to_numpy())
        d = runs[batch]
        single = d[d.set == "single"]
        sim = pd.read_parquet(next((m.RUNS / batch / "output").glob(f"{single.run.iloc[0]}/**/seed=*/meta/simulation.parquet")))
        start = int(sim.start_time.iloc[0])
        end_h = float(single.end_h.median())
        hosts = int(single.total_hosts.iloc[0])
        spec, power = host_text(host)
        fmt = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%d %b %Y")  # noqa: E731
        cols[name] = {
            "Tasks": f"{len(trace):,}",
            "Period": f"{fmt(start)} to {fmt(start + end_h * m.HOUR_MS)} ({end_h / 24:.0f} d)",
            "Mean task length (h)": f"{trace.duration.mean() / m.HOUR_MS:.1f}",
            "Demand, mean / peak (tasks at once if started on submission)": f"{demand_mean:,.0f} / {demand_peak:,}",
            "Running, mean / peak (single-zone runs)": f"{single.running_mean.median():,.0f} / {int(single.running_peak.median()):,}",
            "Load (busy host-hours / (hosts x hours))": f"{100 * single.busy_host_hours.median() / (hosts * end_h):.0f} %",
            "Hosts (total)": f"{hosts:,}",
            "Host": spec,
            "Power, idle to max": power,
        }
    rows = list(next(iter(cols.values())))
    pd.DataFrame([{"row": r, **{c: cols[c][r] for c in cols}} for r in rows]).to_csv(RESULTS / "tab_workloads.csv", index=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Workloads and their hardware")
    parser.add_argument("--refresh", action="store_true", help="read every run's output again instead of the cache")
    args = parser.parse_args()
    RESULTS.mkdir(exist_ok=True)
    runs = {b: m.load(b, args.refresh) for b in BATCHES}
    workloads(runs)
    print(f"written to {RESULTS}: tab_workloads.csv")


if __name__ == "__main__":
    main()
