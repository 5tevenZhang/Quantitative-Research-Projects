"""Diagnostics for clock drift, information sets and fixed coefficients under delay."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from audit import NS, frames
from baseline import frozen, predict
from features import DEEP, MAIN, dataset, model, screens, sec, split, subset
from grid import DELAY, MS, Grid, T, clear, sysinfo
from inference import Ledger, contrast, metrics, save
from transfer import flows, x6


def controls(cache, archive):
    s, bad = sysinfo(cache)
    wall = (s.ts_local - s.ts_local.iat[0]) / 1000
    drift = wall - s.t / 1e6
    lag = s[s.event == "loop_lag"].metric_us / 1000
    save(
        "elapsed",
        [
            dict(
                monotonic_s=s.t.iloc[-1] / NS,
                wall_s=wall.iloc[-1] / 1000,
                relative_drift_ms=drift.iloc[-1],
                ppm=drift.iloc[-1] * 1000 / (s.t.iloc[-1] / NS),
                max_abs_sample_change_ms=drift.diff().abs().max(),
                stalls=len(lag),
                p50_ms=lag.median(),
                max_ms=lag.max(),
            )
        ],
    )
    a, b = [pd.concat(frames(cache, v + "trade"), ignore_index=True) for v in "PL"]
    dt = (a.t - b.t) / MS
    # Confirm agreement by ordinal observation, independent of the incompatible trade identifiers.
    save(
        "perp_pairs",
        [
            dict(
                n=len(a),
                same_price=(a.price == b.price).sum(),
                same_qty=(a.qty == b.qty).sum(),
                same_side=(a.taker_side == b.taker_side).sum(),
                same_exchange_ms=(a.ts_exchange // 1000 == b.ts_exchange // 1000).sum(),
                same_all=(
                    (a.price == b.price)
                    & (a.qty == b.qty)
                    & (a.taker_side == b.taker_side)
                    & (a.ts_exchange // 1000 == b.ts_exchange // 1000)
                ).sum(),
                p05_ms=dt.quantile(0.05),
                p50_ms=dt.median(),
                p95_ms=dt.quantile(0.95),
            )
        ],
    )
    gs = {v: Grid(cache, v) for v in "KPC"}
    X, groups = dataset(gs, "KPC")
    save(
        "columns",
        [
            dict(
                column=c,
                family=g,
                market=c.split("_")[0],
                l1=g not in DEEP,
                bbo_only=g not in DEEP and c.split("_")[1] not in ["age", "updates"],
            )
            for c, g in groups.items()
        ],
    )
    bbo = [
        c
        for c in subset(X, groups, "KPC", "l1")
        if c.split("_")[1] not in ["updates", "age"]
    ]
    logs = []
    rows = []
    fix = []
    bridge = []
    comparison = []
    block = []
    six = x6(gs["K"].at(), gs["P"].at(), flows(cache, "K"), flows(cache, "P"))
    f = frozen(archive)
    old = np.load(cache / "frozen.npz")
    models = {}
    match = np.ones(len(sec), bool)
    for v, g in gs.items():
        for d in DELAY:
            q = g.at(-d)
            match &= q["good"] & (q["age"] <= 1000)
        match &= clear(g.stale, T - 10500 * MS, T)
    for target in "KPC":
        for h in MAIN:
            y = gs[target].ret(h)
            tag = target + str(h)
            ok = screens(gs, bad, "KPC", target, h, logs, tag)
            tr, te = split(ok, h)

            def pred(cols):
                return (
                    model("ridge")
                    .fit(X[cols].values[tr], y[tr])
                    .predict(X[cols].values[te])
                )

            r = pred(bbo)
            p = pred(list(X))
            q = pred(subset(X, groups, "KPC", "l1"))
            for name, z in [("bbo_to_depth", p), ("bbo_to_l1_with_activity", q)]:
                rows.append(
                    dict(
                        target=target,
                        h=h,
                        experiment=name,
                        **contrast(sec[te], y[te], r, z),
                    )
                )
            if target == "C":
                continue
            base = pred(subset(X, groups, "KP"))
            for t in range(28800, 36000, 900):
                take = (sec[te] >= t) & (sec[te] < t + 900)
                block.append(
                    dict(
                        target=target,
                        h=h,
                        start_s=t,
                        **contrast(sec[te][take], y[te][take], base[take], p[take]),
                    )
                )
            # Hold the coefficients, standardization and restricted predictions fixed across delays.
            nt, ne = split(ok & match, h)
            ref = model("ridge").fit(X.values[nt], y[nt])
            kp = X[subset(X, groups, "KP")].values
            models[target, h] = (
                ref,
                ne,
                y,
                model("ridge").fit(kp[nt], y[nt]).predict(kp[ne]),
            )
            # Outcome quality masks can remove quiet intervals after the decision.
            # Alternative: use the last available target state with no future freshness or lag veto.
            safe = screens(gs, [], "KPC", target, 0, logs, tag + "-decision")
            l = Ledger(tag + "-available", safe, logs)
            l.add(
                "only lag warnings known by decision",
                clear(
                    [
                        (x.t, x.t + 250 * MS)
                        for x in s.itertuples()
                        if x.event == "loop_lag"
                    ],
                    T - 11 * NS,
                    T,
                ),
            )
            l.add("label exists in segment", T + h * MS < 36000 * NS)
            nt, ne = split(l.m, h)

            def now(x):
                return model("ridge").fit(x[nt], y[nt]).predict(x[ne])

            rows.append(
                dict(
                    target=target,
                    h=h,
                    experiment="available_state",
                    **contrast(sec[ne], y[ne], now(kp), now(X.values)),
                )
            )
            if target != "K":
                continue
            # Restrict both training and test to the same forecast-eligible timestamps.
            l = Ledger(tag + "-bridge", ok, logs)
            l.add("frozen ready", old["ready"])
            l.add("historical book path", clear(gs["K"].stale, T, T + h * MS))
            nt, ne = split(l.m, h)
            candidates = {
                f"frozen_{name}": predict(f, h // 1000, six[ne], name)
                for name in ["tree", "ridge"]
            }
            candidates.update(
                six_ridge=now(six), KP_ridge=now(kp), KPC_ridge=now(X.values)
            )
            for name, v in candidates.items():
                bridge.append(
                    dict(
                        model=name,
                        h=h,
                        training_rows=0 if "frozen" in name else nt.sum(),
                        **metrics(sec[ne], y[ne], v),
                    )
                )
            for left, right in [
                ("frozen_ridge", "six_ridge"),
                ("six_ridge", "KP_ridge"),
                ("KP_ridge", "KPC_ridge"),
                ("frozen_tree", "KPC_ridge"),
            ]:
                comparison.append(
                    dict(
                        left=left,
                        right=right,
                        h=h,
                        **contrast(sec[ne], y[ne], candidates[left], candidates[right]),
                    )
                )
    for d in DELAY:
        a = dataset(gs, "KPC", {"C": d})[0].values
        for (target, h), (mod, ne, y, b) in models.items():
            fix.append(
                dict(
                    target=target,
                    h=h,
                    ms=d,
                    **contrast(sec[ne], y[ne], b, mod.predict(a[ne])),
                )
            )
    for name, r in [
        ("stress_counts", logs),
        ("input_controls", rows),
        ("fixed_delay", fix),
        ("model_bridge", bridge),
        ("model_bridge_pair", comparison),
        ("coinbase_blocks", block),
    ]:
        save(name, r)


if __name__ == "__main__":
    controls(Path(sys.argv[1]), Path(sys.argv[2]))
