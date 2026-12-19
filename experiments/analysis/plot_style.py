"""
Shared plot style: colours, labels, rcParams and helpers for median lines with IQR bands.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

# Inks and grid
INK, INK_2, GRID = "#0b0b0b", "#52514e", "#e6e5e1"
MUTED = "#8a8984"  # reference series (oracle) and secondary axes
REFERENCE = "#3d3c39"  # the dashed reference line (best single site)

# Policies: one colour per policy family, fixed across experiments
COLOR = {
    "p0": "#2a78d6",  # carbon-blind: random region order
    "p1": "#eb6834",  # greedy: cleanest region now
    "p2": "#1baf7a",  # duration-aware: cleanest over the task's run
    "oracle": MUTED,
    "best_single": REFERENCE,
}
LABEL = {
    "p0": "P0 carbon-blind",
    "p1": "P1 greedy",
    "p2": "P2 duration-aware",
    "oracle": "Oracle (no capacity limit)",
    "best_single": "Best single site",
}
BAND_ALPHA = 0.16

# Categorical slots for anything that is not a policy (continents, zones, ...), in this fixed order
CATEGORICAL = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]
# Diverging scale (e.g. correlation): blue for negative, neutral grey at zero, red for positive
DIVERGING = ["#1f5fae", "#2a78d6", "#efefef", "#e34948", "#a8292a"]
FADED = "#9a9893"  # text and marks that are present but not highlighted


def setup():
    """Return pyplot with a non-interactive backend and the shared rcParams applied."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.size": 9, "axes.titlesize": 10, "axes.titleweight": "bold", "axes.titlelocation": "left",
        "axes.labelcolor": INK_2, "axes.edgecolor": GRID, "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
        "xtick.color": INK_2, "ytick.color": INK_2, "text.color": INK, "legend.frameon": False, "legend.fontsize": 8,
        "lines.linewidth": 2, "lines.markersize": 5, "figure.facecolor": "white", "axes.facecolor": "white",
        "savefig.facecolor": "white", "pdf.fonttype": 42, "ps.fonttype": 42,  # embed TrueType: text stays editable
    })
    return plt


COLUMN_WIDTH = 3.45  # IEEE column width, inches


def figure_setup():
    """setup() plus the compact figure look: small type for one IEEE column, a light grey panel with white grid lines, no
    left or bottom spines, and a white legend frame."""
    plt = setup()
    plt.rcParams.update({
        "font.size": 8, "axes.labelsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 7,
        "lines.linewidth": 1.6, "lines.markersize": 4,
        "axes.facecolor": "#EEF0F3", "grid.color": "white", "grid.linewidth": 1.0,
        "axes.spines.left": False, "axes.spines.bottom": False,
        "legend.frameon": True, "legend.facecolor": "white", "legend.edgecolor": "white", "legend.framealpha": 0.9,
    })
    return plt


def quartiles(values) -> tuple[float, float, float]:
    """(25th percentile, median, 75th percentile), ignoring NaN."""
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    if not len(v):
        return np.nan, np.nan, np.nan
    q25, q50, q75 = np.percentile(v, [25, 50, 75])
    return float(q25), float(q50), float(q75)


def median_band(ax, x, groups, key: str, label: str | None = None, color: str | None = None, linestyle: str = "-",
                marker: str = "o", band: bool = True, hatch: str | None = None, band_alpha: float = BAND_ALPHA,
                zorder: int = 3):
    """Median line with a shaded 25-75 % band. groups: one array of values per x.

    hatch draws the band with a hatch pattern in the series colour (and its edges as thin lines), so that overlapping
    bands stay apart. Returns (medians, legend handle); the handle is a (band, line) tuple, for ax.legend with
    handler_map={tuple: HandlerTuple(ndivide=None)} or ps.legend.
    """
    from matplotlib.patches import Patch

    stats = np.array([quartiles(g) for g in groups])
    color = color or COLOR[key]
    label = label if label is not None else LABEL.get(key, key)
    if band:
        ax.fill_between(x, stats[:, 0], stats[:, 2], color=color, alpha=band_alpha, linewidth=0, zorder=zorder - 1)
        if hatch:
            ax.fill_between(x, stats[:, 0], stats[:, 2], facecolor="none", edgecolor=color, hatch=hatch, linewidth=0,
                            zorder=zorder - 1)
            for k in (0, 2):
                ax.plot(x, stats[:, k], color=color, linewidth=0.7, linestyle="-", zorder=zorder - 1)
    (line,) = ax.plot(x, stats[:, 1], color=color, linestyle=linestyle, marker=marker, markeredgecolor="white",
                      markeredgewidth=0.8, label=label, zorder=zorder)
    if not band:
        return stats[:, 1], line
    patch = Patch(facecolor=color, alpha=band_alpha if not hatch else max(band_alpha, 0.1), edgecolor=color,
                  hatch=hatch, linewidth=0)
    return stats[:, 1], (patch, line)


def legend(ax, handles, labels, **kwargs):
    """Legend that draws (band, line) tuples from median_band as one entry."""
    from matplotlib.legend_handler import HandlerTuple

    return ax.legend(handles, labels, handler_map={tuple: HandlerTuple(ndivide=1, pad=0)}, **kwargs)


def save(fig, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, bbox_inches="tight")
    import matplotlib.pyplot as plt

    plt.close(fig)
