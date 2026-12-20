"""Publish only explicitly selected summaries. Never export the replay cache."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

GROUPS = {
    "quality": "ages asof_checks clock_sources coinbase_frames elapsed feeds hourly_coverage hourly_feeds perp_pairs reconnects repeat_events sessions symbols system_counts trade_clock ticker_capture ticker_counts pool_counts",
    "forecasting": "columns correlations frozen frozen_filters frozen_pair historical_scores pooled_scores pooled_pair pooled_blocks regime_forecasts rolling_hour ablation_adjusted model_bridge model_bridge_pair",
    "cross_exchange": "balanced_refresh coinbase_blocks control_counts delay_adjusted delay_filters families fixed_delay input_controls legacy legacy_filters model_controls pilot_delay pilot_filter_counts refresh stress_counts regime_value",
    "signal_decay": "decay decay_filters extended_decay extended_filters extended_half half_life quoted_costs regime_extension",
    "execution": "boundaries detector_adjusted directional execution_filters markout preprint preprint_counts preprint_pair saving size_bridge timing timing_bridge",
}
NAMES = {
    "historical_scores": "ticker_verification",
    "delay_adjusted": "conditional_delay",
    "pilot_delay": "ols_delay",
    "pilot_filter_counts": "ols_filters",
    "regime_extension": "regime_decay",
}


def export(src, dst):
    def read(k):
        return pd.read_csv(src / f"{k}.csv")

    def put(folder, key, x):
        if "period" in x:
            x["period"] = x.period.replace({"original": "A1", "extension": "A2"})
        if "mse" in x and "rmse" not in x:
            x["rmse"] = np.sqrt(x.mse)
        d = dst / folder
        d.mkdir(parents=True, exist_ok=True)
        x.to_csv(d / (NAMES.get(key, key) + ".csv"), index=False, float_format="%.12g")

    for folder, names in GROUPS.items():
        for name in names.split():
            d = read(name)
            if name == "pooled_blocks":
                d = d.loc[(d["sample"] == "all") & (d.arm == "Pt")].copy()
                assert d.n.min() >= 20
            if name == "historical_scores":
                d["verified_forecasts"] = np.where(
                    d.period == "original", d.verified_forecasts, 0
                )
                d.loc[d.period != "original", "max_abs_error"] = np.nan
            put(folder, name, d)
    for stem in (
        "contrasts",
        "filters",
        "folds",
        "importance",
        "rolling",
        "scores",
        "splits",
    ):
        put(
            "forecasting",
            stem,
            pd.concat(
                [read(stem + "_" + v).assign(target=v) for v in "KPC"],
                ignore_index=True,
            ),
        )
    a = (
        read("parts")
        .merge(read("inventory")[["part", "archive"]], validate="1:1")
        .merge(read("pages").drop(columns="rows"), validate="1:1")
    )
    a = a.sort_values("part")
    a["seam_ms"] = (a.start_s - a.end_s.shift()) * 1000
    s = a.groupby("archive", as_index=False).agg(
        first_part=("part", "min"),
        last_part=("part", "max"),
        parts=("part", "size"),
        rows=("rows", "sum"),
        market=("market", "sum"),
        start_us=("first_local_us", "min"),
        end_us=("last_local_us", "max"),
        backsteps=("backsteps", "sum"),
        frame_back=("frame_back", "sum"),
        frame_jump=("frame_jump", "sum"),
        raw=("raw_present", "sum"),
        validated=("full_validation", "sum"),
        checksum_option=("checksum_verification_enabled", "sum"),
    )
    s["seam_ms"] = a.loc[a.archive.diff().ne(0), "seam_ms"].values
    assert (
        s.rows.sum() == 37003204
        and s.market.sum() == 36991809
        and s.validated.sum() == 4529
    )
    put("quality", "coverage", s)
    put(
        "quality",
        "checksums",
        read("checksum")
        .groupby("venue", as_index=False)[["checked", "mismatches", "scale_violations"]]
        .sum(),
    )
    put(
        "quality",
        "clock_flags",
        read("clock").groupby("clock_status", as_index=False)["n"].sum(),
    )
    cut = np.array([0, 10800, 14400, 18000, 21600, 28800, 36000])
    put(
        "quality",
        "time_cuts",
        pd.DataFrame(
            dict(
                elapsed_s=cut,
                nominal_utc=pd.to_datetime(s.start_us.min(), unit="us", utc=True)
                + pd.to_timedelta(cut, unit="s"),
                purpose=[
                    "start",
                    "fold 1",
                    "fold 2",
                    "fold 3",
                    "fold 4 / validation",
                    "test",
                    "end (exclusive)",
                ],
            )
        ),
    )


if __name__ == "__main__":
    export(*map(Path, sys.argv[1:]))
