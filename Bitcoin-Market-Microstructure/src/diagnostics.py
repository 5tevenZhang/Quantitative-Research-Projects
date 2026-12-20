"""Reconnect and timing audit, including the within-connection Coinbase reseed."""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from audit import NS, frames
from decay import half
from features import sec
from grid import MS, SHIFT, Grid, T, clear, sysinfo
from inference import interval, save, totals
from transfer import P90


def main(cache):
    s, bad = sysinfo(cache)
    d = pd.concat(list(frames(cache, "Ctrade")), ignore_index=True)
    reps = d[d.duplicated("trade_uid", keep=False)]
    assert (
        reps.groupby("trade_uid")[["ts_transaction", "price", "qty", "taker_side"]]
        .nunique()
        .max()
        .max()
        == 1
    )
    du = (
        d[d.duplicated("trade_uid")]
        .groupby("t")
        .size()
        .rename("duplicates")
        .reset_index()
    )
    du["elapsed_s"] = du.t / NS
    save("repeat_events", du.drop(columns="t"))
    books = pd.concat(
        list(frames(cache, "Cbook", ["t", "snapshot", "session_id", "ts_local"])),
        ignore_index=True,
    )
    out = []
    for i in np.where(books.snapshot)[0][1:]:
        r = books.iloc[i]
        prev = books.iloc[i - 1]
        a = prev.t
        b = r.t
        disc = s[(s.event == "disconnect") & (s.t > a) & (s.t < b)]
        out.append(
            dict(
                previous_s=a / NS,
                reset_s=b / NS,
                UTC=pd.to_datetime(r.ts_local, unit="us"),
                between_s=(b - a) / NS,
                event="reconnect" if r.session_id != prev.session_id else "reseed",
                detected_s=disc.t.iloc[0] / NS if len(disc) else np.nan,
                error=disc.detail.iloc[0] if len(disc) else "",
                snap_to_live_ms=(books.iloc[i + 1].t - b) / MS,
                lag_overlap=not clear(bad, a, b),
                grid_gap=int(((T > a) & (T <= b)).sum()),
                affected_5s=int(((T + 5 * NS >= a) & (T - 11 * NS <= b)).sum()),
                affected_30s=int(((T + 30 * NS >= a) & (T - 11 * NS <= b)).sum()),
            )
        )
    save("reconnects", out)
    c = pd.DataFrame(s[s.event == "clock_sample"].detail.map(json.loads).tolist())
    rows = []
    for k, a in c.groupby("source"):
        rows.append(
            dict(
                source=k,
                n=len(a),
                median_rtt_ms=a.rtt_us.median() / 1000,
                p95_rtt_ms=a.rtt_us.quantile(0.95) / 1000,
                median_offset_ms=a.offset_us.median() / 1000,
                p05_offset_ms=a.offset_us.quantile(0.05) / 1000,
                p95_offset_ms=a.offset_us.quantile(0.95) / 1000,
            )
        )
    save("clock_sources", rows)
    # Bow out of uncertain connections. Report sensitivity extending the fixed two-second grid.
    lines = []
    fits = []
    for name in ["frozen", "K", "P", "C"]:
        g = Grid(cache, "K" if name == "frozen" else name)
        z = np.load(cache / ("frozen.npz" if name == "frozen" else f"test_{name}.npz"))
        if name == "frozen":
            p = z["frozen"]
            ok = z["ready"]
            start = 0
            cut = P90
        else:
            p = z["live_KPC"]
            ok = z["past"] & (sec >= 28800)
            start = 28800
            cut = np.quantile(abs(p[z["dev"]]), 0.9)
        delays = np.array(
            SHIFT + [2500, 3000, 3500, 4000, 4500, 5000, 6000, 7000, 8000, 9000, 10000]
        )
        ok &= clear(g.breaks + bad + g.stale, T, T + 15 * NS) & (sec + 15 < 36000)
        paths = []
        for delay in delays:
            a = g.at(delay)
            b = g.at(delay + 5000)
            ok &= a["good"] & b["good"] & (a["age"] <= 5000) & (b["age"] <= 5000)
            paths.append(np.sign(p) * 1e4 * np.log(b["mid"] / a["mid"]))
        move = np.array(paths).T
        for subset, take in [("all", ok), ("strong", ok & (abs(p) >= cut))]:
            _, a = totals(
                sec[take],
                np.column_stack([np.ones(take.sum()), move[take]]),
                900,
                start,
                36000,
                2000,
            )
            r = a[:, 1:] / a[:, [0]]
            hs = np.array([half(row, delays) for row in r])
            q = (
                np.nanquantile(hs[1:], [0.025, 0.975])
                if np.isfinite(hs[1:]).any()
                else [np.nan, np.nan]
            )
            fits.append(
                dict(
                    series=name,
                    subset=subset,
                    n=take.sum(),
                    half_ms=hs[0],
                    lo=q[0],
                    hi=q[1],
                    resolved=np.isfinite(hs[1:]).mean(),
                )
            )
            for j, u in enumerate(delays):
                v, l, h = interval(r[:, j])
                ret, rl, rh = interval(r[:, j] / r[:, 0])
                lines.append(
                    dict(
                        series=name,
                        subset=subset,
                        n=take.sum(),
                        ms=u,
                        bp=v,
                        lo=l,
                        hi=h,
                        retention=ret,
                        ret_lo=rl,
                        ret_hi=rh,
                    )
                )
    save("extended_half", fits)
    save("extended_decay", lines)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
