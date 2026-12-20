"""Render all exhibits directly from the distributed aggregate tables."""

from pathlib import Path

import matplotlib as mpl
import numpy as np
import pandas as pd

mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm

R = Path(__file__).resolve().parents[1]
F = R / "figures"
F.mkdir(exist_ok=True)


def read(stem, ref=False):
    files = [
        p
        for p in (R / "results").glob("*/" + stem + ".csv")
        if (p.parent.name == "kraken") == ref
    ]
    if len(files) != 1:
        raise ValueError((stem, files))
    return pd.read_csv(files[0])


T = "#197367"
C = "#C5572B"
Y = "#BB8628"
G = "#75695D"
GRID = "#E4DED6"
M = {"K": "Kraken spot", "P": "Kraken perp", "C": "Coinbase", "L": "Legacy perp"}
mpl.rcParams.update(
    {
        "font.size": 11,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.spines.bottom": False,
        "axes.titleweight": "bold",
        "axes.titlesize": 12,
        "axes.titlelocation": "left",
        "axes.labelsize": 10.5,
        "axes.axisbelow": True,
        "legend.frameon": False,
        "legend.fontsize": 10,
        "xtick.major.size": 0,
        "ytick.major.size": 0,
        "pdf.fonttype": 42,
        "svg.fonttype": "none",
        "font.family": "DejaVu Sans",
        "axes.labelpad": 7,
        "axes.titlepad": 10,
    }
)


def finish(fig, name):
    for ax in fig.axes:
        ax.tick_params(pad=5)
    for fmt in ("png",):
        fig.savefig(F / (name + "." + fmt), dpi=172, facecolor="white")
    plt.close(fig)


def setup(n=1, h=3.4, share=False):
    return plt.subplots(1, n, figsize=(9, h), layout="constrained", sharey=share)


def zero(a):
    a.grid(axis="y", color=GRID, lw=0.65)
    a.axhline(0, color=G, lw=0.8)


def forest(a, d, y, c, key="gain_pct", marker="o"):
    mid = d[key].values
    a.errorbar(
        mid,
        y,
        xerr=np.array([mid - d[key + "_lo"].values, d[key + "_hi"].values - mid]),
        color=c,
        marker=marker,
        linestyle="none",
        lw=1.6,
        capsize=2.5,
        ms=6,
    )
    a.axvline(0, color=G, lw=0.8)
    a.grid(axis="x", color=GRID, lw=0.6)


def directional():
    fig, axs = setup(2, 3.25, True)
    d = read("families").query("family=='conditional' and level=='depth'")
    keys = ["CK", "CP", "PK", "KP", "KC", "PC"]
    y = np.arange(6)[::-1]
    for a, h in zip(axs, [5000, 30000]):
        m = d[d.h == h].copy()
        m.index = m.source + m.target
        m = m.loc[keys]
        for j, c in [(slice(0, 2), T), (slice(2, None), C)]:
            forest(a, m.iloc[j], y[j], c)
        a.set(
            yticks=y,
            yticklabels=[M[k[0]] + "  →  " + M[k[1]] for k in keys],
            xlim=(-5.4, 5.4),
            xticks=[-4, -2, 0, 2, 4],
            xlabel="MSE reduction (%)",
            title=f"{h//1000} seconds",
        )
        a.margins(y=0.13)
    finish(fig, "01_information")


def streams():
    fig, (a, b) = setup(2, 3.05)
    d = read("feeds")
    x = np.arange(4)
    for i, (ch, field, name, c) in enumerate(
        [
            ("book", "hz", "Book frames", T),
            ("book", "bbo_changes", "Best quote changes", C),
            ("ticker", "hz", "Ticker frames", Y),
        ]
    ):
        z = d[d.channel == ch].set_index("feed")[field].reindex(["K", "P", "L", "C"])
        if field != "hz":
            z = z / 36000
        a.bar(x + (i - 1) * 0.22, z, width=0.2, color=c, label=name)
    a.set(
        yscale="log",
        xticks=x,
        xticklabels=["Spot", "Perp", "Legacy", "Coinbase"],
        ylim=(0.5, 3800),
        yticks=[1, 10, 100, 1000],
        yticklabels=["1", "10", "100", "1,000"],
        title="Events per second  /  log scale",
    )
    a.grid(axis="y", color=GRID)
    a.legend(ncol=2, loc="upper center", fontsize=8.5, handlelength=1, columnspacing=1)
    t = read("ages").query("channel=='book' and stamp!='adjusted_envelope'")
    y = np.arange(5)[::-1]
    for i, ((v, stamp), name, c) in enumerate(
        zip(
            [
                ("K", "envelope"),
                ("P", "envelope"),
                ("L", "envelope"),
                ("C", "envelope"),
                ("C", "latest_event"),
            ],
            ["Spot", "Perp", "Legacy", "CB message", "CB event"],
            [C, T, Y, G, G],
        )
    ):
        r = t[(t.feed == v) & (t.stamp == stamp)].iloc[0]
        b.hlines(y[i], r.p05_ms, r.p95_ms, lw=3, color=c, alpha=0.55)
        b.scatter(r.p50_ms, y[i], s=50, color=c)
        b.text(r.p50_ms + 10, y[i] + 0.12, f"{r.p50_ms:.0f}", va="bottom", fontsize=9)
    b.set(
        yticks=y,
        yticklabels=["Spot", "Perp", "Legacy", "CB message", "CB event"],
        xlabel="Milliseconds from printed timestamp",
        title="Apparent age  /  median and 5–95%",
        ylim=(-0.5, 4.75),
        xlim=(0, 720),
    )
    b.grid(axis="x", color=GRID)
    finish(fig, "02_feeds")


def models():
    fig, (a, b) = setup(2, 3.2)
    for v, c, m in zip("KPC", [C, T, Y], ["o", "s", "^"]):
        d = read("scores").query("target==@v and sample=='all' and model=='ridge'")
        x = d.h / 1000
        a.plot(x, d.r2 * 100, c=c, label=M[v], marker=m, ms=4)
        b.plot(x, d.nonzero / d.n * 100, c=c, label=M[v], marker=m, ms=4)
    for ax, title in [
        (a, "R² against zero return (%)"),
        (b, "Decisions with a price move (%)"),
    ]:
        zero(ax)
        ax.set(
            xscale="log",
            xticks=[0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60],
            xticklabels=["0.1", ".25", ".5", "1", "2", "5", "10", "30", "60"],
            xlabel="Forecast horizon in seconds",
            title=title,
        )
    b.legend(loc="upper left", fontsize=9)
    finish(fig, "03_horizons")


def feature():
    fig, axs = setup(2, 3.52, True)
    families = [
        "trades",
        "ofi",
        "queue",
        "multi_ofi",
        "replenishment",
        "multi_q",
        "shape",
        "microprice",
    ]
    labels = [
        "Trades",
        "OFI at touch",
        "Touch queues",
        "Deep OFI",
        "Adds and removals",
        "Deep queues",
        "Shape",
        "Microprice",
    ]
    y = np.arange(len(families))[::-1]
    d = read("ablation_adjusted").query("h==5000")
    for a, v, c in zip(axs, "KP", [C, T]):
        q = d.query("target==@v").set_index("group").loc[families]
        forest(a, q, y, c)
        a.set(
            yticks=y,
            yticklabels=labels,
            xlabel="MSE reduction (%)",
            title=M[v],
            xlim=(-2.7, 1.25),
            xticks=[-2, -1, 0, 1],
        )
        a.margins(y=0.1)
    finish(fig, "04_ablation")


def delay():
    fig, axs = setup(2, 3.45, True)
    for a, v in zip(axs, "KP"):
        tab = read("conditional_delay").query("h==5000 and source=='C' and target==@v")
        for i, (typ, d, c, mark) in enumerate(
            [
                ("Endpoint", tab.query("rule=='endpoint'"), T, "o"),
                ("Strict", tab.query("rule=='strict'"), C, "s"),
                (
                    "Fixed coefficients",
                    read("fixed_delay").query("h==5000 and target==@v"),
                    G,
                    "^",
                ),
            ]
        ):
            d = d.sort_values("ms")
            a.plot(
                d.ms,
                d.gain_pct,
                lw=1.9 if i == 0 else 1.35,
                marker=mark,
                ms=4,
                label=typ,
                color=c,
                linestyle=["-", "--", ":"][i],
            )
            if i == 0:
                a.fill_between(d.ms, d.gain_pct_lo, d.gain_pct_hi, color=T, alpha=0.12)
        zero(a)
        a.set(
            title="Coinbase  →  " + M[v],
            xticks=[0, 62, 131, 193, 250, 375, 500],
            xlabel="Added delay on Coinbase (ms)",
        )
    axs[0].set_ylabel("MSE reduction (%)")
    axs[1].legend(fontsize=9, loc="upper right")
    finish(fig, "05_delay")


def decay():
    fig, (a, b) = setup(2, 3.42)
    d = read("decay", True).query("rule=='p90'")
    for period, c, name, m in [
        ("A1", C, "A1", "s"),
        ("A2", Y, "A2", "^"),
    ]:
        r = d[d.period == period]
        a.plot(r.ms / 1000, r.retention * 100, marker=m, ms=4, color=c, label=name)
    t = read("decay").query("series=='frozen' and category=='strong'")
    a.plot(
        t.ms / 1000,
        100 * t.move / t.move.iloc[0],
        marker="o",
        ms=4,
        color=T,
        label="B",
    )
    a.axhline(50, color=G, ls="--", lw=1)
    a.set(
        xlabel="Entry and exit delay (s)",
        ylabel="Retention (%)",
        title="Common two-second design",
        ylim=(0, 108),
    )
    a.legend(fontsize=9, ncol=3, loc="lower left", columnspacing=0.9, handlelength=1.2)
    q = read("extended_decay").query("series=='frozen' and subset=='strong'")
    b.plot(q.ms / 1000, q.retention * 100, color=T, marker="o", ms=3.7)
    b.fill_between(q.ms / 1000, q.ret_lo * 100, q.ret_hi * 100, color=T, alpha=0.13)
    b.axhline(50, color=G, ls="--", lw=1)
    half = (
        read("extended_half")
        .query("series=='frozen' and subset=='strong'")
        .half_ms.iloc[0]
        / 1000
    )
    b.scatter([half], [50], c=C, s=34, zorder=10)
    b.annotate(
        f"{half:.2f} s",
        xy=(half, 50),
        xytext=(4.2, 76),
        arrowprops={"color": G, "arrowstyle": "->"},
    )
    b.set(
        xlabel="Entry and exit delay (s)",
        title="Ten-second delay grid  /  B",
        ylabel="Retention (%)",
    )
    for ax in (a, b):
        ax.grid(axis="y", color=GRID)
    finish(fig, "06_decay")


def heat():
    fig, axs = setup(2, 3.52, True)
    cm = LinearSegmentedColormap.from_list("cost", ["#E9A381", "#FAF7EF", "#85C6AF"])
    for a, key, name in zip(axs, ["all", "strong"], ["All signals", "Strong signals"]):
        d = read("directional").query("period=='whole' and size==0.001 and rule==@key")
        data = d.pivot(index="fee", columns="ms", values="net_bp")
        cap = d[d.fee == 0].set_index("ms").break_even
        a.imshow(
            data,
            cmap=cm,
            norm=TwoSlopeNorm(vmin=-2, vcenter=0, vmax=0.75),
            aspect="auto",
        )
        a.set(
            yticks=range(len(data)),
            yticklabels=[f"{x:g}" for x in data.index],
            xticks=range(len(data.columns)),
            xticklabels=data.columns,
            xlabel="Execution delay (ms)",
            title=name + "  /  net bp",
        )
        for (i, j), val in np.ndenumerate(data.to_numpy()):
            a.text(
                j,
                i,
                f"{val:.2f}",
                ha="center",
                va="center",
                fontsize=9,
                bbox=dict(
                    facecolor=cm(TwoSlopeNorm(vmin=-2, vcenter=0, vmax=0.75)(val)),
                    edgecolor="none",
                    pad=0.4,
                ),
            )
        a.set_xticklabels(
            [f"{x}\n{v:.3f}" for x, v in zip(data.columns, cap)], fontsize=9
        )
        a.set_xlabel("Delay (ms) and break-even fee (bp per side)")
    axs[0].set_ylabel("Fee per side (bp)")
    finish(fig, "07_costs")


def timing():
    fig, (a, b) = setup(2, 3.27)
    x = np.arange(4)
    d = read("saving").query(
        "base=='twap' and period=='whole' and ms==100 and fee==5 and size<5"
    )
    for i, (n, c, name) in enumerate(
        [("frozen", C, "Model"), ("frozen_depth", T, "Depth-aware")]
    ):
        r = d[d.alternative == n]
        a.errorbar(
            x + (i - 0.5) * 0.13,
            r.saving_bp,
            yerr=np.array([r.saving_bp - r.lo, r.hi - r.saving_bp]),
            marker="o",
            linestyle="none",
            capsize=3,
            label=name,
            color=c,
        )
    zero(a)
    a.set(
        xticks=x,
        xticklabels=["0.001", "0.01", "0.1", "1"],
        title="Savings versus TWAP (bp)",
        xlabel="Order size (BTC)",
        xlim=(-0.45, 3.45),
    )
    a.legend(loc="lower left", fontsize=9)
    r = read("detector_adjusted")
    b.errorbar(
        r.ms,
        r.gain_pct,
        yerr=np.array([r.gain_pct - r.gain_pct_lo, r.gain_pct_hi - r.gain_pct]),
        capsize=3,
        marker="s",
        ms=4,
        color=T,
    )
    zero(b)
    b.set(
        xticks=[0, 100, 250, 500, 750, 1000],
        title="Coinbase markout gain (%)",
        xlabel="Minimum age of signal (ms)",
    )
    finish(fig, "08_execution")


def stability():
    fig, (a, b) = setup(2, 3.0)
    d = read("coinbase_blocks")
    for ax, h in zip([a, b], (5000, 30000)):
        for i, (v, c) in enumerate(zip("KP", [C, T])):
            r = d[(d.h == h) & (d.target == v)]
            ax.bar(
                np.arange(1, 9) + (i - 0.5) * 0.36,
                r.gain_pct,
                width=0.35,
                label=M[v],
                color=c,
            )
        ax.set(
            xticks=range(1, 9),
            title=f"{h//1000} seconds",
            xlabel="Test block  /  15 minutes each",
        )
        zero(ax)
    a.set_ylabel("MSE reduction (%)")
    a.legend(fontsize=9, ncol=2, loc="upper left")
    a.set_ylim(top=a.get_ylim()[1] * 1.22)
    finish(fig, "09_stability")


def architecture():
    from matplotlib.patches import FancyBboxPatch

    fig, ax = plt.subplots(figsize=(9, 3.85))
    fig.subplots_adjust(left=0.005, right=0.995, bottom=0.01, top=0.99)
    ax.set(xlim=(0, 9), ylim=(0, 4.2))
    ax.axis("off")
    nodes = [
        ("Receive", "Kraken spot + futures", "Coinbase spot"),
        ("Stamp", "Local receipt order", "Exchange time for audit"),
        ("Validate", "Seed, update, reset", "Sequence and CRC checks"),
        ("Persist", "Partitioned Parquet", "Separate session logs"),
        ("Screen", "Gaps, stalls, staleness", "Resets split valid intervals"),
        ("Align", "Causal as-of features", "Within-session returns"),
        ("Estimate", "Frozen model transfer", "Purged expanding windows"),
        ("Compare", "Matched loss differences", "Block intervals and Holm"),
        ("Simulate", "Depth, shortfall, fees", "Passive trade markouts"),
    ]
    pts = []
    for i, (title, left, right) in enumerate(nodes):
        j = i // 3
        x = 0.1 + (i % 3 if j != 1 else 2 - i % 3) * 3.12
        y = 2.99 - 1.433 * j
        pts.append((x, y))
        ax.add_patch(
            FancyBboxPatch(
                (x, y),
                2.55,
                1.04,
                boxstyle="round,pad=.035,rounding_size=.05",
                facecolor=["#FBEEE5", "#F8F3E6", "#E8F3EE"][j],
                edgecolor="none",
            )
        )
        ax.plot([x + 0.10, x + 0.10], [y + 0.09, y + 0.92], color=[C, Y, T][j], lw=2.3)
        for off, txt, bold in [
            (0.81, f"{i+1:02d}   {title}", True),
            (0.48, left, False),
            (0.2, right, False),
        ]:
            ax.text(
                x + 0.22,
                y + off,
                txt,
                weight="bold" if bold else "normal",
                fontsize=10.6 if bold else 9.3,
                va="center",
            )
    for (x, y), (u, v) in zip(pts, pts[1:]):
        l, r = (
            ((x + 1.28, y - 0.045), (x + 1.28, v + 1.085))
            if x == u
            else (
                ((x + 2.59, y + 0.52), (u - 0.04, y + 0.52))
                if u > x
                else ((x - 0.04, y + 0.52), (u + 2.59, y + 0.52))
            )
        )
        ax.annotate(
            "", xy=r, xytext=l, arrowprops=dict(arrowstyle="->", color=G, lw=1.5)
        )
    finish(fig, "10_architecture")


def pooled():
    fig, axs = setup(2, 3.05)
    q = read("pooled_scores").query("arm=='Pt' and sample=='all'")
    for a, h in zip(axs, [5, 30]):
        for i, (m, c) in enumerate([("ridge", T), ("tree", C)]):
            z = q.query("h==@h and model==@m")
            a.errorbar(
                np.arange(4) + (i - 0.5) * 0.16,
                z.r2 * 100,
                yerr=np.array([z.r2 - z.r2_lo, z.r2_hi - z.r2]) * 100,
                label="Ridge" if i == 0 else "Boosting",
                color=c,
                marker="os"[i],
                ms=5,
                linestyle="none",
                capsize=3,
            )
        zero(a)
        a.set(
            xticks=np.arange(4),
            xticklabels=["A1", "A2", "B", "Pooled"],
            ylabel="Out-of-sample R² (%)",
            title=f"{h} seconds",
            xlim=(-0.45, 3.45),
        )
    axs[0].legend(fontsize=9)
    finish(fig, "11_transfer")


def quality():
    fig, axes = setup(2, 3)
    a, b = axes
    cov = read("hourly_coverage")
    for v, c, m in zip("KPC", [C, T, Y], "os^"):
        z = cov[cov.feed == v]
        a.plot(z.hour, z.fraction * 100, color=c, marker=m, label=M[v], ms=4)
        b.plot(z.hour, z.p95_age_ms, color=c, marker=m, label=M[v], ms=4)
    for ax, title, yl in [
        (a, "Live states within one second", "Share of grid (%)"),
        (b, "95th percentile book age", "Time since receipt (ms)"),
    ]:
        ax.grid(axis="y", color=GRID)
        ax.set(title=title, xticks=range(1, 11), xlabel="Recording hour", ylabel=yl)
    a.set_ylim(bottom=97.3)
    a.legend(fontsize=8.7, loc="lower left", ncol=3, columnspacing=0.8, handlelength=1)
    finish(fig, "12_coverage")


def adverse():
    fig, (a, b) = setup(2, 3.1)
    old = read("markout", True)
    fresh = read("markout").query("period=='whole' and model=='frozen'")
    for name, c, m in zip(["A1", "A2", "B"], [C, Y, T], "os^"):
        z = old.query("period==@name")
        x, y = (fresh.ms, fresh.gap) if name == "B" else (z.lag_ms, z.difference)
        a.plot(x, y, marker=m, ms=4, color=c, label=name)
    zero(a)
    a.set(
        title="Aligned minus opposed (bp)",
        xlabel="Minimum signal age (ms)",
        ylabel="Five-second passive markout",
    )
    a.legend(fontsize=9, ncol=3, loc="upper left")
    q = read("preprint").query(
        "period=='whole' and aggressor=='all' and split=='aligned_opposed' and model=='frozen'"
    )
    for i, (key, c, label) in enumerate(
        [("left_bp", C, "Aligned"), ("right_bp", T, "Opposed")]
    ):
        b.bar(np.arange(len(q)) + 0.35 * (i - 0.5), q[key], 0.34, color=c, label=label)
    zero(b)
    b.set(
        xticks=range(len(q)),
        xticklabels=q.h,
        title="Markouts by horizon  /  B",
        xlabel="Seconds after print",
        ylabel="Mean markout (bp)",
    )
    b.legend(fontsize=9, ncol=2, loc="lower left")
    b.set_ylim(bottom=b.get_ylim()[0] * 1.35)
    finish(fig, "13_markout")


ALL = [
    directional,
    streams,
    models,
    feature,
    delay,
    decay,
    heat,
    timing,
    stability,
    architecture,
    pooled,
    quality,
    adverse,
]
if __name__ == "__main__":
    for fn in ALL:
        fn()
