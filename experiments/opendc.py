"""
Shared by the run scripts: host specs, policies, topology and experiment files, and running OpenDC under a
memory and time watchdog.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import psutil

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
LIB = REPO / "opendc-cli/build/install/OpenDCExperimentRunner/lib"
INPUTS = HERE / "inputs"
RUNS = HERE / "runs"

# Hosts. SURF: the surfsara_sqrt_AT host. Marconi: the Marconi topology's host (GPU power per GPU).
SURF_HOST = {
    "cpu": {"coreCount": 16, "coreSpeed": "2.1 GHz"},
    "memory": {"size": "100000 MiB"},
    "cpuPowerModel": {"type": "sqrt", "idlePower": "32 Watts", "maxPower": "180 Watts"},
}
MARCONI_HOST = {
    "cpu": {"coreCount": 32, "coreSpeed": "3100 Mhz"},
    "gpu": {"count": 4, "coreCount": 5120, "coreSpeed": "1530 Mhz"},
    "memory": {"size": "256 GiB"},
    "cpuPowerModel": {"type": "sqrt", "idlePower": "225.0 W", "maxPower": "525.0 W"},
    "gpuPowerModel": {"type": "linear", "idlePower": "50.0 W", "maxPower": "300.0 W"},
}
WORKLOADS = {"surf": "../Workloads/surf", "marconi": "../Workloads/marconi_new"}  # relative to the input root

# Policies: the region scheduler's picker
FILTERS = [{"type": "compute"}, {"type": "vcpu", "allocationRatio": 1.0}, {"type": "ram", "allocationRatio": 1.0}]


def p0(seed: int) -> dict:
    """P0: carbon-blind, a random region order per task."""
    return {"type": "randomOrder", "seed": seed}


P1 = {"type": "greedyCarbon"}  # the cleanest region now
P2 = {"type": "durationCarbon", "nowWeight": 0.0, "forecastWeight": 1.0}  # the cleanest region over the task's run

EXPORT = {"exportInterval": "1 hours", "filesToExport": ["datacenter", "task"],
          "columns": {"task": {"type": "only", "columns": ["timestamp", "task_id", "host_id", "schedule_time", "finish_time", "scheduling_delay"]}}}


# ---------------------------------------------------------------------------------------------------------------------
# Writing topologies and experiments
# ---------------------------------------------------------------------------------------------------------------------


class Batch:
    """The folders of one batch of runs under runs/<name>/."""

    def __init__(self, name: str):
        self.dir = RUNS / name
        self.topologies = self.dir / "topologies"
        self.experiments = self.dir / "experiments"
        self.output = self.dir / "output"
        self.logs = self.dir / "logs"
        self.summary = self.dir / "summary.csv"
        self.index = self.dir / "index.csv"

    def write_topology(self, name: str, zones: list[str], host: dict, hosts_per_dc: int) -> str:
        """runs/<batch>/topologies/<name>.json; returns its path relative to the input root."""
        self.topologies.mkdir(parents=True, exist_ok=True)
        dcs = [{
            "name": f"DC-{z}",
            "region": z,
            "clusters": [{"name": f"C-{z}", "hosts": [{"name": f"H-{z}", "count": hosts_per_dc, **host}]}],
            "powerSource": {"carbon": {"type": "trace", "source": {"type": "named", "name": f"inputs/traces/{z}.parquet"}}},
        } for z in zones]
        (self.topologies / f"{name}.json").write_text(json.dumps({"datacenters": dcs}, indent=4))
        return (self.topologies / f"{name}.json").relative_to(HERE).as_posix()

    def write_experiment(self, run: str, topology: str, workload: str, picker: dict) -> None:
        self.experiments.mkdir(parents=True, exist_ok=True)
        experiment = {
            "name": run,
            "topologies": [{"importFrom": topology}],
            "workloads": [{"type": "trace", "source": {"type": "named", "name": WORKLOADS[workload]}}],
            "allocationPolicies": [{"type": "region", "filters": FILTERS, "picker": picker}],
            "exportModels": [EXPORT],
            "runs": 1,
        }
        (self.experiments / f"{run}.json").write_text(json.dumps(experiment, indent=4))

    def write_index(self, rows: list[dict]) -> pd.DataFrame:
        index = pd.DataFrame(rows)
        index.to_csv(self.index, index=False, float_format="%.4f")
        return index

    # -----------------------------------------------------------------------------------------------------------------
    # Running
    # -----------------------------------------------------------------------------------------------------------------

    def output_complete(self, run: str) -> bool:
        found = list((self.output / run).glob("**/seed=*/meta/task.parquet"))
        return bool(found) and found[0].stat().st_size >= 8

    def last_status(self, run: str) -> str | None:
        if not self.summary.exists():
            return None
        s = pd.read_csv(self.summary)
        s = s[s.run == run]
        return None if s.empty else str(s.status.iloc[-1])

    def done(self, run: str) -> bool:
        return self.output_complete(run) and self.last_status(run) == "exit 0"

    def run_one(self, run: str, heap_gb: int, timeout_min: float, min_available_gb: float) -> dict:
        out = self.output / run
        if out.exists():
            shutil.rmtree(out)
        self.logs.mkdir(parents=True, exist_ok=True)
        gc_log = self.logs / f"{run}.gc.log"
        java = Path(os.environ["JAVA_HOME"]) / "bin" / "java.exe" if os.environ.get("JAVA_HOME") else "java"
        cmd = [str(java), f"-Xmx{heap_gb}g", f"-Xlog:gc:file={gc_log.as_posix()}", "-classpath", str(LIB / "*"),
               "org.opendc.cli.MainKt", "--input-root", str(HERE), "run", str(self.experiments / f"{run}.json"),
               "-o", str(out), "--no-progress", "--no-summary"]
        start = time.monotonic()
        peak_rss, min_available, stopped = 0, psutil.virtual_memory().available, None
        with open(self.logs / f"{run}.log", "w") as log:
            proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
            ps = psutil.Process(proc.pid)
            while proc.poll() is None:
                try:
                    peak_rss = max(peak_rss, ps.memory_info().rss)
                except psutil.Error:
                    pass
                available = psutil.virtual_memory().available
                min_available = min(min_available, available)
                if available < min_available_gb * 2**30:
                    stopped = f"stopped: available memory {available / 2**30:.2f} GB"
                elif time.monotonic() - start > timeout_min * 60:
                    stopped = f"stopped: timeout {timeout_min:g} min"
                if stopped:
                    proc.kill()
                    break
                time.sleep(0.5)
            proc.wait()
        wall = time.monotonic() - start
        text = (self.logs / f"{run}.log").read_text(errors="replace")
        status = stopped or ("OutOfMemoryError" if "OutOfMemoryError" in text else f"exit {proc.returncode}")
        if status == "exit 0" and not self.output_complete(run):
            status = "exit 0 but output incomplete"
        before, live = gc_heap(gc_log)
        return {"run": run, "status": status, "wall_s": round(wall, 1), "heap_limit_gb": heap_gb,
                "peak_heap_before_gc_gb": round(before, 2), "live_heap_gb": round(live, 2),
                "peak_rss_gb": round(peak_rss / 2**30, 2), "min_available_gb": round(min_available / 2**30, 2),
                "finished_at": datetime.now().isoformat(timespec="seconds")}

    def append_summary(self, row: dict) -> None:
        new = not self.summary.exists()
        with open(self.summary, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(row))
            if new:
                w.writeheader()
            w.writerow(row)

    def run_all(self, runs: list[str], args: argparse.Namespace) -> None:
        """Run every run in [runs] that is not done yet, one at a time."""
        todo = [r for r in runs if not self.done(r)]
        print(f"{self.dir.name}: {len(runs)} runs selected, {len(runs) - len(todo)} already done, {len(todo)} to do "
              f"(-Xmx{args.heap_gb}g)", flush=True)
        batch, failures = time.monotonic(), 0
        for i, run in enumerate(todo, 1):
            row = self.run_one(run, args.heap_gb, args.timeout_min, args.min_available_gb)
            self.append_summary(row)
            print(f"[{i}/{len(todo)}] {row['status']:<10} {run} ({row['wall_s']} s, live heap {row['live_heap_gb']} GB, "
                  f"rss {row['peak_rss_gb']} GB; batch {(time.monotonic() - batch) / 60:.1f} min)", flush=True)
            failures = 0 if row["status"] == "exit 0" else failures + 1
            if failures >= args.stop_after_failures:
                print(f"stopping: {failures} failed runs in a row", flush=True)
                break
        print(f"done; summary: {self.summary}", flush=True)


def gc_heap(gc_log: Path) -> tuple[float, float]:
    """(Most heap in use before a collection, most still in use after one), in GB, from the GC log."""
    if not gc_log.exists():
        return float("nan"), float("nan")
    pairs = [(int(a), int(b)) for a, b in re.findall(r"(\d+)M->(\d+)M\(\d+M\)", gc_log.read_text(errors="replace"))]
    if not pairs:
        return float("nan"), float("nan")
    return max(p[0] for p in pairs) / 1024, max(p[1] for p in pairs) / 1024


def add_run_args(parser: argparse.ArgumentParser, heap_gb: int | None, timeout_min: float | None) -> None:
    """The flags every runner shares. A default of None is filled in by the runner after parsing."""
    parser.add_argument("--only", help="these runs only, comma-separated names as in index.csv")
    parser.add_argument("--heap-gb", type=int, default=heap_gb,
                        help="Java heap per run in GB" + (f" (default {heap_gb})" if heap_gb else ""))
    parser.add_argument("--timeout-min", type=float, default=timeout_min,
                        help="stop a run after this many minutes" + (f" (default {timeout_min:g})" if timeout_min else ""))
    parser.add_argument("--min-available-gb", type=float, default=0.75, help="stop a run if free memory falls below this")
    parser.add_argument("--stop-after-failures", type=int, default=3, help="stop the batch after this many failed runs in a row")
    parser.add_argument("--write-only", action="store_true", help="write the topologies, experiments and index; run nothing")


def parse_range(text: str | None) -> set[int] | None:
    """'1-5' or '1,3,7' (or a mix) as a set of numbers; None if not given."""
    if not text:
        return None
    out = set()
    for part in text.split(","):
        a, _, b = part.partition("-")
        out.update(range(int(a), int(b or a) + 1))
    return out
