"""Final aggregate diagnostics and independent time-grid checks."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from audit import NS
from decay import half
from features import MAIN, feature, sec
from grid import DELAY, MS, Grid, T, clear, sysinfo
from inference import Ledger, save, totals
from integrity import OUT
from transfer import P90


def read(s):
    return pd.read_csv(OUT / (s + ".csv"))


def run(cache):
    # Single-block windows are point summaries only.
    for stem in ["rolling_" + v for v in "KPC"] + ["coinbase_blocks"]:
        d = read(stem)
        save(
            stem, d[[k for k in d if not k.endswith(("_lo", "_hi")) and k != "p_sign"]]
        )
    ledger = []
    reg = []
    checks = []
    windows = []
    coverage = []
    s, bad = sysinfo(cache)
    for v in "KPCL":
        g = Grid(cache, v)
        for d in sorted(
            set(
                [-u for u in DELAY]
                + [-u - 1000 for u in DELAY]
                + [0, 250, 500, 1000, 5000, 30000]
            )
        ):
            a = g.at(d)
            lag = T + d * MS - a["ts"]
            mask = a["good"]
            assert (lag[mask] >= 0).all()
            checks.append(
                dict(
                    feed=v,
                    offset_ms=d,
                    valid=mask.sum(),
                    future_receipts=(lag[mask] < 0).sum(),
                    min_age_ns=lag[mask].min(),
                )
            )
        a = g.at()
        for h in range(10):
            inside = sec // 3600 == h
            first = inside & a["good"]
            fresh = first & (a["age"] <= 1000)
            coverage.append(
                dict(
                    feed=v,
                    hour=h + 1,
                    seconds=inside.sum(),
                    good=first.sum(),
                    fresh=fresh.sum(),
                    fraction=fresh.sum() / inside.sum(),
                    p95_age_ms=np.quantile(a["age"][first], 0.95),
                )
            )
    save("asof_checks", checks)
    save("hourly_coverage", coverage)
    for name in ["frozen", "K", "P", "C"]:
        old = name == "frozen"
        g = Grid(cache, "K" if old else name)
        z = np.load(cache / ("frozen.npz" if old else f"test_{name}.npz"))
        p = z["frozen" if old else "live_KPC"]
        ready = z["ready"] if old else (z["past"] & (sec >= 28800))
        tr = (sec < 21600) if old else z["dev"]
        strong = P90 if old else np.quantile(abs(p[tr]), 0.9)
        start = 0 if old else 28800
        delays = read("extended_decay").ms.unique()
        l = Ledger(name, ready, ledger)
        l.add("remaining 15s", sec + 15 < 36000)
        l.add("no scheduler stall", clear(bad, T, T + 15 * NS))
        l.add("complete path", clear(g.breaks + g.stale, T, T + 15 * NS))
        move = []
        for d in delays:
            a = g.at(d)
            b = g.at(d + 5000)
            l.add(
                str(d) + "ms endpoints",
                a["good"] & b["good"] & (a["age"] <= 5000) & (b["age"] <= 5000),
            )
            move.append(np.sign(p) * g.ret(5000, d))
        move = np.array(move).T
        regimes = {
            "volatility": feature(g)["volatility"]["rv10"],
            "touch_size": g.at()["sz"],
            "spread": g.at()["sp"],
            "depth25": g.field("depth"),
            "intensity": g.field("count5"),
            "strength": abs(p),
        }
        for key, x in regimes.items():
            cut = strong if key == "strength" else np.median(x[tr])
            high = x >= cut if key == "strength" else x > cut
            for group, take in [("low", l.m & ~high), ("high", l.m & high)]:
                _, a = totals(
                    sec[take],
                    np.column_stack([np.ones(take.sum()), move[take]]),
                    900,
                    start,
                    36000,
                    2000,
                )
                with np.errstate(all="ignore"):
                    r = a[:, 1:] / a[:, [0]]
                hs = np.array([half(row, delays) for row in r])
                lo, hi = (
                    np.nanquantile(hs[1:], [0.025, 0.975])
                    if np.isfinite(hs[1:]).any()
                    else [np.nan, np.nan]
                )
                reg.append(
                    dict(
                        series=name,
                        group=key,
                        category=group,
                        cutoff=cut,
                        n=take.sum(),
                        half_ms=hs[0],
                        lo=lo,
                        hi=hi,
                        resolved=np.isfinite(hs[1:]).mean(),
                        zero_bp=r[0, 0],
                        two_bp=r[0, 8],
                    )
                )
    save("regime_extension", reg)
    save("extended_filters", ledger)
    # Construct genuine rolling one-hour scores every 15 min in the final two hours.
    from inference import metrics

    for v in "KPC":
        d = np.load(cache / ("test_" + v + ".npz"))
        for h in MAIN:
            t = d[f"{h}_times"]
            y = d[f"{h}_y"]
            for start in range(28800, 32401, 900):
                use = (t >= start) & (t < start + 3600)
                for model in ("ridge", "ols", "gbt"):
                    windows.append(
                        dict(
                            target=v,
                            h=h,
                            model=model,
                            start_s=start,
                            end_s=start + 3600,
                            **metrics(t[use], y[use], d[f"{h}_{model}"][use]),
                        )
                    )
    save("rolling_hour", windows)
    cap = read("directional")
    # Explicit fee boundaries for each rule on complete exits only.
    cap = cap[(cap.fee == 0) & cap.complete]
    save(
        "boundaries",
        cap[
            [
                "period",
                "model",
                "ms",
                "size",
                "rule",
                "candidates",
                "unfilled_entry",
                "trades",
                "break_even",
            ]
        ],
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
