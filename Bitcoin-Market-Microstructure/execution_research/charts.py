"""Create the figures from aggregate CSVs only."""

from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "figures"
INK = "#142D48"
SUB = "#445C70"
TEAL = "#00796D"
ORANGE = "#B64A20"
LIGHT = "#DCE5EB"
PERIODS = [
    ("original", "Original evaluation", TEAL),
    ("extension", "Later recording", ORANGE),
]


def data(s):
    return pd.read_csv(ROOT / "results" / (s + ".csv"))


def canvas():
    plt.rcParams.update(
        {
            "font.size": 11,
            "font.family": "DejaVu Sans",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.spines.bottom": False,
            "axes.spines.left": False,
            "text.color": INK,
            "axes.labelcolor": SUB,
            "xtick.color": SUB,
            "ytick.color": INK,
            "xtick.major.size": 0,
            "ytick.major.size": 0,
            "axes.axisbelow": True,
        }
    )


def write(fig, name):
    fig.savefig(OUT / (name + ".png"), dpi=195, facecolor="white")
    plt.close(fig)


def legend(fig, items):
    fig.legend(
        [Line2D([0], [0], lw=2.0, marker="o", ms=6, color=c) for label, c in items],
        [label for label, c in items],
        loc="upper center",
        ncol=2,
        frameon=False,
        bbox_to_anchor=(0.54, 1.01),
        fontsize=10.5,
        columnspacing=2.4,
    )


def forest(name, labels, groups, xlabel, limits, ticks):
    fig, ax = plt.subplots(figsize=(9.6, 3.55))
    fig.subplots_adjust(left=0.247, right=0.96, bottom=0.20, top=0.84)
    y = np.arange(len(labels))[::-1]
    ax.set_xlim(*limits)
    ax.set_xticks(ticks)
    ax.xaxis.set_major_formatter(
        FuncFormatter(lambda v, _: "0" if abs(v) < 1e-8 else f"{v:g}".replace("-", "−"))
    )
    ax.grid(axis="x", color=LIGHT, lw=0.8)
    ax.axvline(0, color=INK, lw=1.2)
    ax.set_ylim(-0.5, len(y) - 0.5)
    ax.set_yticks(y, labels)
    ax.set_xlabel(xlabel, labelpad=8)
    for i, (key, title, color) in enumerate(PERIODS):
        v = np.array(groups[key])
        ax.errorbar(
            v[:, 0],
            y + 0.135 - i * 0.27,
            xerr=[v[:, 0] - v[:, 1], v[:, 2] - v[:, 0]],
            fmt="o",
            color=color,
            lw=1.7,
            ms=6.6,
            capsize=3,
            mec="white",
            mew=0.9,
        )
    legend(fig, [(label, c) for _, label, c in PERIODS])
    write(fig, name)


def pairplot(name, df, x, series, terms, colors, ylabel, ticks=None):
    fig, axes = plt.subplots(1, 2, figsize=(9.6, 3.55), sharey=True)
    fig.subplots_adjust(left=0.085, bottom=0.2, wspace=0.14, right=0.97, top=0.755)
    for ax, (tag, title, _) in zip(axes, PERIODS):
        g = df[df.period == tag].sort_values(x)
        ax.grid(axis="y", color=LIGHT, lw=0.8)
        ax.axhline(0, lw=1, color=SUB)
        for term, c in zip(series, colors):
            ax.plot(g[x], g[term], lw=2.25, color=c, marker="o", markersize=4.0)
        ax.set_title(title, loc="left", pad=9, weight="bold", fontsize=11.5)
        if ticks is not None:
            ax.set_xscale("symlog", linthresh=50)
            ax.set_xticks(ticks, [str(t) for t in ticks])
            ax.minorticks_off()
            ax.set_xlabel("Simulated delay (ms)", labelpad=8)
        else:
            ax.set_xlabel("Elapsed hours", labelpad=8)
        ax.tick_params(labelsize=10)
    axes[0].set_ylabel(ylabel)
    legend(fig, list(zip(terms, colors)))
    write(fig, name)


def render():
    OUT.mkdir(exist_ok=True)
    canvas()
    a = data("alignment").query("lag_ms==100 and horizon_s==5")
    w = data("within_second").query("lag_ms==100")
    groups = {}
    timing = {}
    for tag, _, _ in PERIODS:
        cols = ["difference", "low_bp", "high_bp"]
        groups[tag] = (
            a[a.period == tag]
            .set_index("side")
            .loc[["both", "passive_ask", "passive_bid"], cols]
            .values.tolist()
        )
        groups[tag].append(w[w.period == tag][cols].values[0].tolist())
        df = (
            data("benchmarks")
            .query("lag_ms==100 and period==@tag")
            .set_index("benchmark")
        )
        timing[tag] = df.loc[
            ["immediate", "random", "twap"], ["saving_bp", "low_bp", "high_bp"]
        ].values
    forest(
        "passive_gap",
        ["All scored trades", "Passive sellers", "Passive buyers", "Matched seconds"],
        groups,
        "Five-second passive markout difference (bp)   ·   aligned minus opposed",
        (-2.55, 0.32),
        [-2.5, -2, -1.5, -1, -0.5, 0],
    )
    forest(
        "order_savings",
        ["Immediate execution", "Random timing", "Five equal slices"],
        timing,
        "Savings from signal timing (bp)   ·   positive values favor the signal",
        (-0.16, 0.205),
        [-0.15, -0.1, -0.05, 0, 0.05, 0.1, 0.15, 0.2],
    )
    pairplot(
        "latency",
        data("latency").query("rule=='p90'"),
        "delay_ms",
        ["signed_mid_bp", "touch_gross_bp"],
        ["Midpoint move", "Crossing both spreads, before fees"],
        [TEAL, ORANGE],
        "Mean signed return (bp)",
        [0, 25, 50, 100, 250, 500, 1000, 2000],
    )
    path = (
        data("pnl")
        .query("rule=='all'")
        .pivot(index=["period", "hours"], columns="fee_bp_side", values="net_usd")
        .reset_index()
    )
    path = pd.concat(
        [
            path,
            pd.DataFrame(
                [{"period": t, "hours": 0, 0.0: 0.0, 5.0: 0.0} for t, _, _ in PERIODS]
            ),
        ]
    )
    pairplot(
        "directional",
        path,
        "hours",
        [0.0, 5.0],
        ["Before fees", "After 5 bp per side"],
        [TEAL, ORANGE],
        "Cumulative P&L (USD)",
    )
    # Additional fill-cost sensitivity under the same order schedule.
    fig, axes = plt.subplots(1, 2, sharey=True, figsize=(9.6, 3.55))
    fig.subplots_adjust(left=0.09, right=0.965, bottom=0.2, wspace=0.16, top=0.77)
    for ax, (tag, title, c) in zip(axes, PERIODS):
        tab = data("depth").query("period==@tag and lag_ms==100")
        ax.axhline(0, color=SUB, lw=1)
        ax.grid(axis="y", color=LIGHT)
        for size, col in [(0.0005, TEAL), (0.001, INK), (0.01, ORANGE)]:
            g = tab[tab.size_btc == size]
            ax.plot(
                g.extra_bp,
                g.saving_bp,
                marker="o",
                color=col,
                label=f"{size:g} BTC",
                lw=2.1,
                ms=5,
            )
        ax.set_xticks([0, 2, 4, 6, 8, 10])
        ax.set_title(title, loc="left", pad=9, weight="bold", fontsize=11.5)
        ax.set_xlabel(
            "Extra cost on undisplayed quantity (bp)", labelpad=7, fontsize=10.5
        )
    axes[0].set_ylabel("Mean savings (bp)")
    fig.legend(
        *axes[0].get_legend_handles_labels(), ncol=3, loc="upper center", frameon=False
    )
    write(fig, "residual_cost")


if __name__ == "__main__":
    render()
