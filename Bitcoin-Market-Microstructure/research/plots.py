"""Figures for the research notebook, using saved development validation measurements."""

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import FuncFormatter

TEAL = "#007b76"
ORANGE = "#b35523"
GREY = "#526577"
PURPLE = "#76549a"


def style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color("#a8b4ba")
    ax.tick_params(colors="#35434b")
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#e4e9eb", linewidth=0.7)
    ax.axhline(0, color="#7b888f", linewidth=0.9)


def delay_curves(metrics):
    colors = {"spot_fresh": TEAL, "perp_fresh": ORANGE, "all_old": GREY}
    names = {
        "spot_fresh": "Refresh spot",
        "perp_fresh": "Refresh perpetual",
        "all_old": "Age all four feeds",
    }
    fig, axes = plt.subplots(1, 2, figsize=(10.3, 3.8), layout="constrained")
    for ax, h in zip(axes, (5, 30)):
        data = metrics[(metrics.fold == "pooled") & (metrics.h == h)]
        for key in names:
            part = data[data.arm == key].sort_values("lag_ms")
            ax.plot(
                part.lag_ms,
                part.r2_zero,
                color=colors[key],
                marker="o",
                markersize=3.8,
                linewidth=1.9,
                label=names[key],
            )
        ax.set_title(f"{h}-second spot return", loc="left", fontweight="bold")
        ax.set_xscale("symlog", linthresh=50, linscale=0.7)
        ax.set_xticks([0, 50, 250, 1000, 5000], ["0", "50", "250", "1,000", "5,000"])
        ax.axvline(250, ls=":", color="#75858d", lw=0.9)
        ax.set_xlabel("Imposed delay (ms)")
        ax.set_ylabel("R² against a zero return")
        ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:.3f}"))
        style(ax)
    axes[0].legend(fontsize=8, frameon=False, loc="lower left")
    return fig


def control_intervals(controls):
    keys = [
        ("frozen", "Original ridge"),
        ("basis_removed_refit", "Refit without basis"),
        ("arm_specific_refit", "Refit each availability case"),
        ("clock_guards_off", "Include clock-change windows"),
        ("nonoverlap", "Non-overlapping returns"),
        ("equal_one_sided_arrival_mass", "Equalize one-sided arrivals"),
        ("both_updated", "Both feeds updated"),
        ("both_comparable_counts_and_ages", "Comparable counts and ages"),
    ]
    data = controls[controls.h == 5].set_index("check")
    fig, ax = plt.subplots(figsize=(8.8, 4.3), layout="constrained")
    for k, (key, _) in enumerate(keys):
        v = data.loc[key]
        color = TEAL if key in {"frozen", "equal_one_sided_arrival_mass"} else GREY
        ax.plot([v.low, v.high], [k, k], color=color, lw=2)
        ax.scatter(v.delta, k, color=color, s=30, zorder=3)
    ax.axvline(0, color="#687780", lw=1)
    ax.set_yticks(range(len(keys)), [name for _, name in keys])
    ax.invert_yaxis()
    ax.set_xlabel("Five-second ΔR²  (positive favors refreshing spot)")
    ax.set_xticks([-0.004, 0, 0.004, 0.008, 0.012, 0.016])
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:.3f}"))
    ax.grid(axis="x", color="#e4e9eb", linewidth=0.7)
    ax.set_axisbelow(True)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.tick_params(axis="y", length=0)
    return fig


def return_alignment(crossed):
    fig, ax = plt.subplots(figsize=(9.2, 4), layout="constrained")
    order = [
        "spot_queue_delta",
        "perp_queue_delta",
        "spot_basis_delta",
        "perp_basis_delta",
        "spot_spread_delta",
    ]
    names = [
        "Spot queue",
        "Perpetual queue",
        "Spot basis leg",
        "Perpetual basis leg",
        "Spot spread",
    ]
    data = (
        crossed[crossed.h == 5]
        .pivot(index="feature", columns="timing", values="estimate")
        .loc[order]
    )
    x = np.arange(len(names))
    width = 0.23
    for k, (key, label, color) in enumerate(
        (
            ("early", "First second", TEAL),
            ("late", "Seconds 1–5", ORANGE),
            ("magnitude", "Forecast magnitude", PURPLE),
        )
    ):
        ax.bar(x + width * (k - 1), data[key], width, color=color, label=label)
    ax.set_xticks(x, names)
    ax.set_ylabel("Contribution to five-second ΔR²")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:.3f}"))
    style(ax)
    ax.legend(ncols=3, loc="upper right", fontsize=8, frameon=False)
    return fig
