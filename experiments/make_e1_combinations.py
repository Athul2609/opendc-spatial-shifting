"""
Choose E1's 30 four-zone combinations from the 12 zones in ZONES (k-means on trace features, balanced zone counts).

Usage: python make_e1_combinations.py [--seed 42] [--out PATH]
Reads inputs/traces/; writes inputs/e1_combinations.csv.
"""
from __future__ import annotations

import argparse
import itertools
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans

HERE = Path(__file__).resolve().parent
TRACES = HERE / "inputs" / "traces"
OUT = HERE / "inputs" / "e1_combinations.csv"

# The 12 zones, two per class of mean (clean, mid, dirty) x variability (flat, variable), each drawn at random (seed 42)
# from the zones of its class. The order matters: it fixes the order of the zones in a combination.
ZONES = ["BE", "NO-NO1", "US-NW-BPAT", "DK-DK1", "IT-NO", "ES", "GB", "AT", "SG", "ZA", "JP-TK", "PL"]

WINDOW = (pd.Timestamp("2022-06-30 00:00"), pd.Timestamp("2022-11-07 00:00"))  # [start, end): the features' hours
K = 30
SIZE = 4
MIN_COUNT, MAX_COUNT = 7, 13
FEATURES = ["spread", "potential", "dominance", "correlation"]
DROP_ABOVE = 0.9
COLUMNS = ["combo_id", "zones", "zone_1", "zone_2", "zone_3", "zone_4", *FEATURES, "cleanest_zone", "cluster",
           "cluster_size", "distance_to_centre", "nearest_in_cluster", "blind_mean", "ideal_mean"]


# Step 1: features

def load() -> np.ndarray:
    series = [pd.read_parquet(TRACES / f"{z}.parquet").set_index("timestamp").carbon_intensity for z in ZONES]
    frame = pd.concat(series, axis=1, keys=ZONES)
    frame = frame[(frame.index >= WINDOW[0]) & (frame.index < WINDOW[1])]
    if frame.isna().any().any():
        raise SystemExit("the traces do not share the same hours")
    return frame.to_numpy()


def features(x: np.ndarray) -> pd.DataFrame:
    corr = np.corrcoef(x, rowvar=False)
    rows = []
    for combo in itertools.combinations(range(len(ZONES)), SIZE):
        c = list(combo)
        sub = x[:, c]
        hourly_min, hourly_mean = sub.min(axis=1), sub.mean(axis=1)
        cleanest = int(np.argmin(sub.mean(axis=0)))
        rows.append({
            "zones": "+".join(ZONES[i] for i in c),
            **{f"zone_{k + 1}": ZONES[i] for k, i in enumerate(c)},
            "spread": float((sub.max(axis=1) - hourly_min).mean()),
            "potential": float(100 * (1 - hourly_min.mean() / hourly_mean.mean())),
            "dominance": float(100 * (sub.argmin(axis=1) == cleanest).mean()),
            "correlation": float(np.mean([corr[i, j] for i, j in itertools.combinations(c, 2)])),
            "cleanest_zone": ZONES[c[cleanest]],
            "blind_mean": float(hourly_mean.mean()),
            "ideal_mean": float(hourly_min.mean()),
        })
    return pd.DataFrame(rows)


def drop_correlated(fc: pd.DataFrame) -> tuple[list[str], list[str]]:
    keep, notes = list(FEATURES), []
    for a, b in itertools.combinations(FEATURES, 2):
        r = fc.loc[a, b]
        if abs(r) <= DROP_ABOVE or a not in keep or b not in keep:
            continue
        drop = b if a == "potential" else a if b == "potential" else b
        keep.remove(drop)
        notes.append(f"|r({a}, {b})| = {abs(r):.3f} > {DROP_ABOVE}: dropped {drop}")
    return keep, notes


# Steps 2 and 3: clusters, and one balanced pick per cluster

def cluster(df: pd.DataFrame, kept: list[str], seed: int) -> pd.DataFrame:
    z = (df[kept] - df[kept].mean()) / df[kept].std(ddof=0)
    km = KMeans(n_clusters=K, n_init=100, random_state=seed).fit(z.to_numpy())
    # Number the clusters by their centroid's potential, highest first
    centroid_potential = pd.DataFrame(km.cluster_centers_, columns=kept)["potential"]
    order = {old: new for new, old in enumerate(centroid_potential.sort_values(ascending=False).index)}
    labels = np.array([order[l] for l in km.labels_])
    centers = km.cluster_centers_[[old for old, _ in sorted(order.items(), key=lambda kv: kv[1])]]
    out = df.assign(cluster=labels + 1)
    out["distance_to_centre"] = np.linalg.norm(z.to_numpy() - centers[labels], axis=1)
    out["cluster_size"] = out.cluster.map(out.cluster.value_counts())
    return out


def imbalance(picks: dict[int, int], df: pd.DataFrame) -> tuple[int, float, pd.Series]:
    chosen = df.loc[list(picks.values())]
    counts = (pd.Series(chosen[[f"zone_{k + 1}" for k in range(SIZE)]].to_numpy().ravel()).value_counts()
              .reindex(ZONES, fill_value=0))
    off = int((MIN_COUNT - counts).clip(lower=0).sum() + (counts - MAX_COUNT).clip(lower=0).sum())
    return off, float(chosen.distance_to_centre.sum()), counts


def pick(df: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    members = {c: g.sort_values(["distance_to_centre", "zones"]).index.tolist() for c, g in df.groupby("cluster")}
    picks = {c: m[0] for c, m in members.items()}
    start, _, _ = imbalance(picks, df)
    swaps = 0
    while True:
        off, dist, _ = imbalance(picks, df)
        best = None
        for c, m in members.items():
            for row in m[1:]:
                if row == picks[c]:
                    continue
                t_off, t_dist, _ = imbalance({**picks, c: row}, df)
                if (t_off, t_dist) < (off, dist) and (best is None or (t_off, t_dist) < best[0]):
                    best = ((t_off, t_dist), c, row)
        if best is None or best[0][0] == off and off == 0:
            break
        picks[best[1]] = best[2]
        swaps += 1
    off, _, _ = imbalance(picks, df)
    note = (f"balance: nearest-to-centre picks were {start} zone appearances outside {MIN_COUNT}..{MAX_COUNT}; "
            f"{swaps} swap(s) later {off}" + ("" if off == 0 else " (could not be balanced)"))
    sel = df.loc[[picks[c] for c in sorted(picks)]].copy()
    sel.insert(0, "combo_id", [f"combo_{c:02d}" for c in sel.cluster])
    sel["nearest_in_cluster"] = [picks[c] == members[c][0] for c in sorted(picks)]
    return sel, note


def main() -> None:
    parser = argparse.ArgumentParser(description="Choose E1's 30 four-region combinations.")
    parser.add_argument("--seed", type=int, default=42, help="k-means random_state")
    parser.add_argument("--out", type=Path, default=OUT, help=f"output CSV (default {OUT.relative_to(HERE)})")
    args = parser.parse_args()

    df = features(load())
    fc = df[FEATURES].corr()
    kept, drop_notes = drop_correlated(fc)
    df = cluster(df, kept, args.seed)
    sel, pick_note = pick(df)
    _, _, counts = imbalance({i: i for i in sel.index}, df)
    sel[COLUMNS].to_csv(args.out, index=False, float_format="%.4f")

    pd.set_option("display.width", 220)
    print(f"{len(df)} combinations of {SIZE} from {len(ZONES)} zones")
    print("\nfeature correlation across the combinations:")
    print(fc.round(3).to_string())
    print("\n" + ("\n".join(drop_notes) if drop_notes else f"no pair has |r| > {DROP_ABOVE}: all four features kept"))
    print(f"clustering on: {', '.join(kept)}")
    print(pick_note)
    print("zone counts across the 30:", counts.to_dict())
    print(f"\nwritten {args.out}")


if __name__ == "__main__":
    main()
