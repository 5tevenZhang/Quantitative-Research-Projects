"""Read the sealed CSVs to build the final report, without a model or a raw capture."""

from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
LABELS = {
    "spot_book": "Spot quotes",
    "perp_book": "Perpetual quotes",
    "spot_trades": "Spot trades",
    "perp_trades": "Perpetual trades",
}
MODELS = {"ridge": "Ridge", "boosted_trees": "Boosted trees"}
MODEL_NAMES = tuple(MODELS)

BLUE, TEAL, ORANGE = "#335d86", "#007c75", "#b6532a"


def read_results(path):
    p = Path(path)
    tables = {
        k: pd.read_csv(p / (k + ".csv"))
        for k in (
            "comparison",
            "holdout_stability",
            "holdout_intervals",
            "paired_advantage",
            "quality_by_feed",
            "quality_hourly",
        )
    }
    tables["capture_coverage"] = {"boundary_utc": "2026-12-06T19:47:25.337Z"}
    tables["validation_paired"] = pd.read_csv(p / "paired_gain.csv").query('model=="boosted_trees"')
    return tables


def md_table(cols, rows):
    return "\n".join(
        [
            "| " + " | ".join(cols) + " |",
            "| " + " | ".join(["---"] * len(cols)) + " |",
            *["| " + " | ".join(str(item) for item in row) + " |" for row in rows],
        ]
    )


def headline(d):
    rows = []
    for period in ("validation", "holdout"):
        for h in (5, 30):
            for model in MODEL_NAMES:
                v = d["comparison"].query("period==@period & horizon_s==@h & model==@model").iloc[0]
                rows.append(
                    [
                        period.capitalize(),
                        str(h),
                        MODELS[model],
                        f"{int(v.n_validation):,}",
                        f"{v.r2_zero:+.5f}",
                        f"{v.pearson_ic:+.4f}",
                        f"{100*v.directional_accuracy:.2f}%",
                        f"{int(v.n_directional):,}",
                        f"{v.rmse_bp:.4f}",
                    ]
                )
    return md_table(
        [
            "Period",
            "Horizon (s)",
            "Model",
            "N",
            "R² vs zero",
            "Pearson IC",
            "Sign accuracy",
            "Qualifying moves",
            "RMSE (bp)",
        ],
        rows,
    )


def paired_table(d):
    rows = []
    for period, key in (("Validation", "validation_paired"), ("Holdout", "paired_advantage")):
        for v in d[key].itertuples():
            rows.append(
                [
                    period,
                    v.horizon_s,
                    f"{v.delta_r2:+.5f}",
                    f"[{v.delta_r2_ci_low:+.5f}, {v.delta_r2_ci_high:+.5f}]",
                    f"{100*v.relative_mse_reduction_vs_ridge:+.2f}%",
                    v.n_blocks,
                ]
            )
    return md_table(
        [
            "Period",
            "Horizon (s)",
            "Tree minus ridge ΔR²",
            "Paired 95% interval",
            "MSE reduction",
            "15-min bins",
        ],
        rows,
    )


def style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", color="#e4eaec")
    ax.set_axisbelow(True)
    ax.tick_params(labelsize=9)


def metric_figure(d):
    fig, axes = plt.subplots(2, 2, figsize=(11, 7.0), layout="constrained")
    met = d["comparison"]
    intervals = d["holdout_intervals"]
    order = [(5, "ridge"), (5, "boosted_trees"), (30, "ridge"), (30, "boosted_trees")]
    for ax, (metric, name, scale) in zip(
        axes.ravel(),
        [
            ("r2_zero", "R² against zero", 1),
            ("pearson_ic", "Pearson IC", 1),
            ("directional_accuracy", "Conditional sign accuracy (%)", 100),
            ("rmse_bp", "RMSE (bp)", 1),
        ],
    ):
        for x, (h, model) in enumerate(order):
            sub = met[(met.horizon_s == h) & (met.model == model)].set_index("period")
            for period, offset, color in (("validation", -0.10, BLUE), ("holdout", 0.10, TEAL)):
                val = sub.loc[period, metric] * scale
                ax.scatter(
                    x + offset,
                    val,
                    color=color,
                    s=40,
                    label=period.capitalize() if x == 0 else None,
                    zorder=3,
                )
                if period == "holdout":
                    r = intervals[
                        (intervals.horizon_s == h)
                        & (intervals.model == model)
                        & (intervals.metric == metric)
                    ].iloc[0]
                    ax.vlines(x + offset, r.low * scale, r.high * scale, color=color, lw=1.6)
        ax.set_title(name, loc="left", fontweight="bold")
        ax.set_xticks(range(4), ["5 s ridge", "5 s trees", "30 s ridge", "30 s trees"])
        ax.margins(x=0.12)
        style(ax)
        if metric in ("r2_zero", "pearson_ic"):
            ax.axhline(0, color="#869299", lw=0.8)
    axes[0, 0].legend(frameon=False, fontsize=9)
    return fig


def stability_figure(d):
    fig, axes = plt.subplots(1, 2, figsize=(10.5, 3.7), layout="constrained")
    s = d["holdout_stability"].query('scope=="two_hour"')
    for ax, h in zip(axes, (5, 30)):
        for model, color in (("ridge", BLUE), ("boosted_trees", TEAL)):
            v = s[(s.horizon_s == h) & (s.model == model)].copy()
            v["order"] = v.segment.astype(int)
            v = v.sort_values("order")
            ax.plot(v.order, v.r2_zero, marker="o", color=color, label=MODELS[model])
        ax.set(
            title=f"{h}-second forward return",
            xlabel="Two-hour segment since split",
            ylabel="Holdout R² against zero",
        )
        ax.axhline(0, color="#7b898f", lw=0.9)
        ax.set_xticks(sorted(s.segment.astype(int).unique()))
        style(ax)
    axes[0].legend(frameon=False, fontsize=8)
    return fig


def quality_figure(d):
    fig, ax = plt.subplots(figsize=(10.2, 3.9), layout="constrained")
    for (feed, v), color in zip(d["quality_hourly"].groupby("feed"), [ORANGE, "#83599b", TEAL, BLUE]):
        ax.plot(
            pd.to_datetime(v.start_utc, utc=True),
            v.messages_per_s,
            label=LABELS[feed],
            color=color,
            lw=1.6,
        )
    ax.axvline(
        pd.Timestamp(d["capture_coverage"]["boundary_utc"]),
        ls="--",
        color="#46565c",
        label="Holdout begins",
    )
    ax.set(ylabel="Receipts per second (hourly mean)", xlabel="UTC")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b\n%H:%M"))
    ax.legend(ncols=3, fontsize=8, frameon=False)
    style(ax)
    return fig
