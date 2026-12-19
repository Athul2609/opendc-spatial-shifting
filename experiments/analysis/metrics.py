"""
Per-run metrics (above-idle carbon, oracle, turned-away share, timing, delays) read from OpenDC's output.

load(batch) joins runs/<batch>/index.csv with the metrics, cached in runs/<batch>/metrics.csv.
"""
from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
EXPERIMENTS = HERE.parent
sys.path.insert(0, str(EXPERIMENTS))
from opendc import INPUTS, MARCONI_HOST, RUNS, SURF_HOST  # noqa: E402

HOST = {"e1": SURF_HOST, "e2-surf": SURF_HOST, "e2-marconi": MARCONI_HOST, "e3": SURF_HOST}
COLUMNS = ["above_idle_carbon_kg", "above_idle_energy_kwh", "oracle_kg", "total_carbon_kg", "idle_carbon_kg",
           "decision_us", "search_us", "placement_attempts", "end_h", "tasks", "turned_away_pct",
           "turned_away_taskhours_pct", "tasks_placed", "tasks_finished", "tasks_waited", "waited_pct",
           "delay_mean_min", "delay_p95_min", "delay_mean_waited_min", "delay_max_min", "busy_host_hours",
           "running_mean", "running_peak"]
MIN_MS = 60_000
NEAR_ZERO = ["CA-QC", "SE-SE3", "NO-NO1"]
J_PER_KWH = 3.6e6
HOUR_MS = 3_600_000


def watts(text: str) -> float:
    value, unit = str(text).split()
    return float(value) * (1000 if unit.lower().startswith("k") else 1)


def idle_w(host: dict) -> float:
    """Idle power of one host: CPU idle plus, per GPU, GPU idle."""
    w = watts(host["cpuPowerModel"]["idlePower"])
    if "gpu" in host:
        w += host["gpu"].get("count", 1) * watts(host["gpuPowerModel"]["idlePower"])
    return w


@lru_cache(maxsize=None)
def traces() -> tuple[np.ndarray, pd.DataFrame]:
    """Hourly trace timestamps (epoch ms) and intensities (gCO2/kWh), one column per zone; all share the same hours."""
    frames = {}
    for f in sorted((INPUTS / "traces").glob("*.parquet")):
        t = pd.read_parquet(f).sort_values("timestamp")
        ts = t.timestamp.astype("datetime64[ms]").astype("int64").to_numpy()
        frames[f.stem] = pd.Series(t.carbon_intensity.to_numpy(float), index=ts)
    frame = pd.DataFrame(frames)
    if frame.isna().any().any():
        raise SystemExit("the traces do not share the same hours")
    return frame.index.to_numpy(), frame


def run_dir(output: Path, run: str) -> Path:
    found = sorted(p.parent for p in (output / run).glob("**/seed=*/dataCenter.parquet"))
    if not found:
        raise SystemExit(f"{run}: no output under {output / run}")
    return found[0]


def run_metrics(batch: str, d: Path, picker: str) -> dict:
    trace_ts, ci = traces()
    t0 = int(pd.read_parquet(d / "meta" / "simulation.parquet").start_time.iloc[0])
    meta_dc = pd.read_parquet(d / "meta" / "dataCenter.parquet")
    zone_of_dc = dict(zip(meta_dc.data_center_id, meta_dc.data_center_name.str.removeprefix("DC-")))
    hosts = pd.read_parquet(d / "meta" / "host.parquet").merge(pd.read_parquet(d / "meta" / "cluster.parquet"), on="cluster_id")
    hosts_per_dc = hosts.data_center_id.value_counts()
    idle = idle_w(HOST[batch])

    out = pd.read_parquet(d / "dataCenter.parquet").drop_duplicates(["timestamp", "data_center_id"], keep="last")
    energy = out.pivot(index="timestamp", columns="data_center_id", values="energy_usage").sort_index()
    carbon = out.pivot(index="timestamp", columns="data_center_id", values="carbon_emission").sort_index()
    edges = np.concatenate([[0], energy.index.to_numpy(dtype=np.int64)])  # ms from the start
    end = int(edges[-1])

    # Above-idle carbon and energy, per data center
    grid = np.unique(np.concatenate([[t0, t0 + end], trace_ts[(trace_ts > t0) & (trace_ts < t0 + end)]]))
    hour = np.searchsorted(trace_ts, grid[:-1], side="right") - 1
    if (hour < 0).any():
        raise SystemExit(f"{d}: the run starts before the traces")
    lengths = np.diff(grid).astype(float)
    total_kg = idle_kg = energy_kwh = 0.0
    for dc in energy.columns:
        n = int(hosts_per_dc.get(dc, 0))
        ci_ms = float((ci[zone_of_dc[dc]].to_numpy()[hour] * lengths).sum())  # integral of the trace, gCO2/kWh x ms
        total_kg += float(carbon[dc].iloc[-1]) / 1000
        idle_kg += n * idle / 1000 / J_PER_KWH * ci_ms / 1000
        energy_kwh += float(energy[dc].iloc[-1]) / J_PER_KWH - n * idle * end / 1000 / J_PER_KWH
    carbon_kg = total_kg - idle_kg

    # Oracle: the above-idle energy profile (constant within an export interval) x the lowest intensity of the zones
    total_j = np.concatenate([[0.0], energy.to_numpy(float).sum(axis=1)])
    above_j = np.diff(total_j) - len(hosts) * idle * np.diff(edges) / 1000
    absolute = t0 + edges
    pieces = np.unique(np.concatenate([absolute, trace_ts[(trace_ts > absolute[0]) & (trace_ts < absolute[-1])]]))
    interval = np.searchsorted(absolute, pieces[:-1], side="right") - 1
    kwh = (above_j / np.diff(absolute))[interval] * np.diff(pieces) / J_PER_KWH
    zones = [zone_of_dc[dc] for dc in energy.columns]
    lowest = ci[zones].to_numpy()[np.searchsorted(trace_ts, pieces[:-1], side="right") - 1].min(axis=1)
    oracle_kg = float((kwh * lowest).sum() / 1000)

    stats = json.loads((d / "meta" / "scheduler.json").read_text())
    placements = stats["placements"]
    row = {"above_idle_carbon_kg": carbon_kg, "above_idle_energy_kwh": energy_kwh, "oracle_kg": oracle_kg,
           "total_carbon_kg": total_kg, "idle_carbon_kg": idle_kg,
           "decision_us": stats["decision_nanos"] / placements / 1000,
           "search_us": stats["search_nanos"] / placements / 1000,
           "placement_attempts": int(stats["placement_attempts"]), "end_h": end / HOUR_MS,
           "tasks": int(placements), "turned_away_pct": np.nan, "turned_away_taskhours_pct": np.nan}

    # Per task: its host, when it started and finished, and how long it waited (task.parquet has a row per task per
    # export, so take the last host, the first start, the last finish and the largest delay)
    task = pd.read_parquet(d / "task.parquet", columns=["task_id", "host_id", "schedule_time", "finish_time", "scheduling_delay"])
    task = task.groupby("task_id").agg(host=("host_id", "last"), start=("schedule_time", "min"),
                                       finish=("finish_time", "max"), delay=("scheduling_delay", "max"))
    delay = task.delay.fillna(0).to_numpy(float)
    waited = delay > 0
    ran = task.dropna(subset=["start", "finish"])
    run_ms = (ran.finish - ran.start).to_numpy(float)
    # tasks running at once: +1 at each start, -1 at each finish; at the same moment the finish counts first
    times = np.concatenate([ran.start.to_numpy(float), ran.finish.to_numpy(float)])
    steps = np.concatenate([np.ones(len(ran)), -np.ones(len(ran))])
    order = np.lexsort((steps, times))
    row.update({"tasks_placed": int(task.start.notna().sum()), "tasks_finished": int(task.finish.notna().sum()),
                "tasks_waited": int(waited.sum()), "waited_pct": float(100 * waited.mean()),
                "delay_mean_min": float(delay.mean() / MIN_MS), "delay_p95_min": float(np.percentile(delay, 95) / MIN_MS),
                "delay_mean_waited_min": float(delay[waited].mean() / MIN_MS) if waited.any() else 0.0,
                "delay_max_min": float(delay.max() / MIN_MS), "busy_host_hours": float(run_ms.sum() / HOUR_MS),
                "running_mean": float(run_ms.sum() / end), "running_peak": int(np.cumsum(steps[order]).max())})

    if picker == "greedyCarbon" and len(zones) > 1:
        # The region each task ran in against the cleanest region of the set when it was placed
        dc_of_host = dict(zip(hosts.host_id, hosts.data_center_id))
        placed = task.dropna(subset=["host", "start"])
        at = np.searchsorted(trace_ts, t0 + placed.start.to_numpy(np.int64), side="right") - 1
        ci_tasks = ci[zones].to_numpy()[at]  # tasks x zones
        column = {dc: i for i, dc in enumerate(energy.columns)}
        ran_in = np.array([column[dc_of_host[int(h)]] for h in placed.host])
        away = ci_tasks[np.arange(len(placed)), ran_in] > ci_tasks.min(axis=1) + 1e-9
        hours = (placed.finish - placed.start).to_numpy(float)
        row["turned_away_pct"] = float(100 * away.mean())
        row["turned_away_taskhours_pct"] = float(100 * hours[away].sum() / hours.sum())
    return row


def summary(batch: str) -> pd.DataFrame:
    """Wall time and peak memory per run: the last attempt in the batch's summary.csv that ended with exit 0."""
    path = RUNS / batch / "summary.csv"
    if not path.exists():
        return pd.DataFrame(columns=["run", "wall_s", "peak_rss_gb"])
    s = pd.read_csv(path)
    s = s[s.status == "exit 0"].drop_duplicates("run", keep="last")
    return s[["run", "wall_s", "peak_rss_gb"]]


def load(batch: str, refresh: bool = False) -> pd.DataFrame:
    """index.csv of [batch] joined with each run's metrics; runs without output are left out (with a note).
    refresh ignores the cache and reads every run's output again (after rerunning runs under the same names)."""
    index = pd.read_csv(RUNS / batch / "index.csv", keep_default_na=False, na_values=[""])
    output = RUNS / batch / "output"
    cache = RUNS / batch / "metrics.csv"
    have = pd.read_csv(cache) if cache.exists() and not refresh else pd.DataFrame(columns=["run"])
    if len(have) and not set(COLUMNS) <= set(have.columns):
        print(f"{batch}: the cache lacks new columns, reading every run again", flush=True)
        have = pd.DataFrame(columns=["run"])
    new, missing = [], []
    for r in index.itertuples():
        if r.run in set(have.run):
            continue
        if not any((output / r.run).glob("**/seed=*/meta/scheduler.json")):
            missing.append(r.run)
            continue
        new.append({"run": r.run, **run_metrics(batch, run_dir(output, r.run), r.picker)})
        if len(new) % 50 == 0:
            print(f"{batch}: {len(new)} runs read", flush=True)
    if new:
        have = pd.concat([have, pd.DataFrame(new)], ignore_index=True) if len(have) else pd.DataFrame(new)
        have.to_csv(cache, index=False, float_format="%.10g")
    if missing:
        print(f"{batch}: {len(missing)} runs have no output yet, left out (e.g. {missing[0]})", flush=True)
    return index.merge(have, on="run", how="inner").merge(summary(batch), on="run", how="left")


def has_near_zero(zones: str) -> bool:
    return any(z in zones.split("+") for z in NEAR_ZERO)
