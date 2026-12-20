"""Kraken spot displayed-depth simulation, implementation shortfall and markouts."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from audit import NS, frames
from grid import MS, Grid, T, asof, clear, sysinfo
from inference import Ledger, contrast, gap, mean_ci, save
from transfer import P90

sec = T // NS
LAGS = [0, 50, 100, 250, 500, 1000]
SIZES = [0.001, 0.01, 0.1, 1.0, 5.0]
FEES = [0.0, 0.1, 0.25, 0.5, 1.0, 5.0]


def sweep(prices, qty, size, skip=0):
    # Consume the displayed ladder in price priority, never invent levels.
    cumulative = np.cumsum(qty, axis=-1)
    x = np.clip(cumulative - np.asarray(skip)[..., None], 0, size)
    amount = np.diff(x, axis=-1, prepend=0.0)
    value = np.sum(amount * prices, axis=-1)
    full = x[..., -1] >= size - 1e-10
    return np.where(full, value / size, np.nan), full


class Ladder:
    def __init__(self, cache):
        data = []
        for f in sorted(cache.glob("depth-*.npz")):
            with np.load(f) as x:
                data.append((x["t"], x["levels"]))
        self.t, self.a = [np.concatenate(v) for v in zip(*data)]
        assert np.all(np.diff(self.t) >= 0)

    def levels(self, t, side):
        j = asof(self.t, t)
        idx = np.where(side > 0, 2, 0)
        return self.a[j, idx], self.a[j, idx + 1], j


def timing(ladder, g, ids, forecasts, period, rows, pairs):
    # Two counterfactual directions at each arrival.
    i = np.repeat(ids, 2)
    side = np.tile([1, -1], len(ids))
    u = T[i]
    m = g.at()["mid"][i]
    rng = np.random.default_rng(71)
    random = rng.integers(0, 5, len(i))
    ix = np.arange(len(i))
    # Forecast timing and current, known price of walking the book.
    px0, q0, _ = ladder.levels(u, side)
    for lag in LAGS:
        when = u[:, None] + np.arange(5) * NS + lag * MS
        px, q, j = ladder.levels(when, side[:, None])
        assert np.all(ladder.t[j] <= when)
        for size in SIZES:
            price, fit = sweep(px, q, size)
            now, ok = sweep(px0, q0, size)
            impact = np.where(ok, 1e4 * side * (now - px0[:, 0]) / m, np.inf)
            # Prior slices deplete repeated receipts. Later distinct receipts expose new states.
            used = np.zeros_like(j, dtype=float)
            for k in range(1, 5):
                used[:, k] = (j[:, :k] == j[:, [k]]).sum(1) * size / 5
            twap, good = sweep(px, q, size / 5, used)
            plans = {
                "immediate": price[:, 0],
                "random": price[ix, random],
                "twap": twap.mean(1),
            }
            for key, f in forecasts.items():
                score = side * f[i]
                plans[key] = np.where(score >= 0, price[:, 0], price[:, 4])
                # Use TWAP if current walk cost exceeds the forecast advantage of immediate release.
                plans[key + "_depth"] = np.where(
                    impact > np.maximum(score, 0) + 1e-10, plans["twap"], plans[key]
                )
            common = np.logical_and.reduce([np.isfinite(a) for a in plans.values()])
            for fee in [0, 1, 5]:
                costs = {
                    k: (1e4 * side * (v - m) + fee * v) / m for k, v in plans.items()
                }
                attr = dict(
                    period=period,
                    ms=lag,
                    size=size,
                    fee=fee,
                    attempts=len(i),
                    common=common.sum(),
                )
                for key, x in costs.items():
                    ok = np.isfinite(x)
                    rows.append(
                        dict(
                            **attr,
                            plan=key,
                            unpriced=(~ok).sum(),
                            mean_bp=x[common].mean(),
                            p95_bp=np.quantile(x[common], 0.95),
                            available_mean_bp=x[ok].mean(),
                            different_from_immediate_price=(
                                plans[key][common] != price[common, 0]
                            ).mean(),
                        )
                    )
                for a, b in (
                    [("immediate", k) for k in forecasts]
                    + [("twap", k) for k in forecasts]
                    + [("twap", k + "_depth") for k in forecasts]
                    + (
                        [("KP", "KPC"), ("KP_depth", "KPC_depth")]
                        if "KP" in plans
                        else []
                    )
                ):
                    d = (costs[a] - costs[b])[common]
                    if fee == 5:
                        val, l, h = mean_ci(i[common], d)
                    else:
                        val, l, h = d.mean(), np.nan, np.nan
                    pairs.append(
                        dict(**attr, base=a, alternative=b, saving_bp=val, lo=l, hi=h)
                    )


def direction(ladder, g, ids, p, period, model, cut, rows, paths):
    m = g.at()["mid"][ids]
    side = np.sign(p[ids])
    t = T[ids]
    for lag in LAGS:
        a, b, _ = ladder.levels(t + lag * MS, side)
        c, d, _ = ladder.levels(t + 5 * NS + lag * MS, -side)
        for size in SIZES:
            x, entered = sweep(a, b, size)
            y, exited = sweep(c, d, size)
            for rule, take in [
                ("all", np.ones(len(ids), bool)),
                ("strong", abs(p[ids]) >= cut),
            ]:
                valid = take & entered & exited
                if valid.sum() == 0:
                    continue
                i = ids[valid]
                gross = size * side[valid] * (y[valid] - x[valid])
                turnover = size * (x[valid] + y[valid])
                slip = (
                    1e4
                    * side[valid]
                    * ((x[valid] - a[valid, 0]) + (c[valid, 0] - y[valid]))
                    / m[valid]
                )
                for fee in FEES:
                    pnl = gross - fee * turnover / 1e4
                    path = np.r_[0.0, np.cumsum(pnl)]
                    start = 28800 if period == "test" else 0
                    blocks = np.bincount(
                        (i - start) // 900,
                        weights=pnl,
                        minlength=(36000 - start) // 900,
                    )
                    bp = 1e4 * pnl / (size * x[valid])
                    if fee == 5 and size == 0.001 and lag == 100:
                        val, lo, hi = mean_ci(i, bp, start=start, end=36000)
                        for k, v in enumerate(np.cumsum(blocks)):
                            paths.append(
                                dict(
                                    period=period,
                                    model=model,
                                    rule=rule,
                                    block=k + 1,
                                    pnl_usd=v,
                                )
                            )
                    else:
                        val, lo, hi = bp.mean(), np.nan, np.nan
                    rows.append(
                        dict(
                            period=period,
                            model=model,
                            ms=lag,
                            size=size,
                            rule=rule,
                            cutoff=cut,
                            fee=fee,
                            candidates=take.sum(),
                            unfilled_entry=(take & ~entered).sum(),
                            unpriced_exit=(take & entered & ~exited).sum(),
                            trades=len(pnl),
                            longs=(side[valid] > 0).sum(),
                            turnover_usd=turnover.sum(),
                            gross_usd=gross.sum(),
                            net_usd=pnl.sum(),
                            net_bp=val,
                            lo=lo,
                            hi=hi,
                            break_even=1e4 * gross.sum() / turnover.sum(),
                            drawdown_usd=np.max(np.maximum.accumulate(path) - path),
                            sharpe=(
                                blocks.mean() / blocks.std(ddof=1)
                                if np.std(blocks) > 0
                                else np.nan
                            ),
                            slippage_bp=slip.mean(),
                            complete=(take & entered & ~exited).sum() == 0,
                        )
                    )


def markout(cache, g, bad, forecasts, period, ready, rows, tests, filters):
    d = pd.read_parquet(cache / "Kprints.parquet")
    top = pd.concat(
        list(frames(cache, "Kbook", ["t", "ask_px", "bid_px"])), ignore_index=True
    )
    mid = 0.5 * (top.ask_px.values + top.bid_px.values)
    bt = top.t.values
    t = d.t.values
    pt = d.price.values
    side = np.where(d.is_buyer_maker, -1.0, 1.0)
    prev = asof(bt, t - 1)
    future = asof(bt, t + 5 * NS)
    base = mid[prev]
    passive = 1e4 * side * (pt - mid[future]) / base
    edge = 1e4 * side * (pt - base) / base
    for delay in LAGS:
        ix = (t - delay * MS - 1) // NS
        mask = Ledger(
            f"prints_{period}_{delay}",
            (t >= ((28800 if period == "test" else 0) * NS)),
            filters,
        )
        mask.add(
            "earlier signal in segment",
            (ix >= (28800 if period == "test" else 0)) & (ix < len(T)),
        )
        mask.add("within recording", (t + 5 * NS <= bt[-1]) & (prev >= 0))
        ix = np.clip(ix, 0, len(T) - 1)
        mask.add("decision eligible", ready[ix])
        mask.add("valid live path", clear(g.breaks + bad + g.stale, T[ix], t + 5 * NS))
        ok = mask.m
        true = passive[ok]
        stamp = t[ok] / NS
        pred = {}
        for name, f in forecasts.items():
            align = side[ok] * f[ix[ok]]
            a = align > 0
            b = align < 0
            delta, l, h = gap(stamp, true, a, b)
            fitted = edge[ok] - align
            pred[name] = fitted

            # Within-forecast-second contrast reduces confounding by directional order bursts.
            def groups(mask):
                q = ix[ok][mask]
                n = np.bincount(q, minlength=len(T))
                avg = np.bincount(q, weights=true[mask], minlength=len(T)) / np.maximum(
                    n, 1
                )
                return n, avg

            n1, u = groups(a)
            n2, w = groups(b)
            matched = (n1 * n2) > 0
            value, ml, mh = mean_ci(sec[matched], (u - w)[matched])
            rows.append(
                dict(
                    period=period,
                    ms=delay,
                    model=name,
                    n=len(true),
                    aligned_n=a.sum(),
                    opposed_n=b.sum(),
                    aligned_bp=true[a].mean(),
                    opposed_bp=true[b].mean(),
                    gap=delta,
                    lo=l,
                    hi=h,
                    within_seconds=matched.sum(),
                    within_gap=value,
                    within_lo=ml,
                    within_hi=mh,
                    mark_mse=np.mean((true - fitted) ** 2),
                    negative_auc=roc_auc_score(true < 0, -fitted),
                    negative_rate=(true < 0).mean(),
                )
            )
        if period == "test":
            tests.append(
                dict(ms=delay, **contrast(stamp, true, pred["KP"], pred["KPC"]))
            )


def run(cache):
    g = Grid(cache, "K")
    s, bad = sysinfo(cache)
    ladder = Ladder(cache)
    frozen = np.load(cache / "frozen.npz")
    new = np.load(cache / "test_K.npz")
    orders = []
    pair = []
    directional = []
    paths = []
    marks = []
    tests = []
    filters = []
    for period in ["whole", "test"]:
        if period == "whole":
            ready = frozen["ready"]
            forecasts = {"frozen": frozen["frozen"]}
        else:
            ready = (sec >= 28800) & new["past"]
            forecasts = {k: new["live_" + k] for k in ["KP", "KPC"]}
        led = Ledger(
            period + " orders", sec >= (28800 if period == "test" else 0), filters
        )
        led.add("ten-second grid", sec % 10 == 0)
        led.add("forecast ready", ready)
        led.add(
            "book and scheduler through 6s",
            clear(g.breaks + g.stale + bad, T, T + 6 * NS) & (sec + 6 < 36000),
        )
        for delay in LAGS:
            for slot in range(6):
                q = g.at(delay + slot * 1000)
                led.add(f"{delay} ms slot {slot}", q["good"] & (q["age"] <= 5000))
                ok = led.m
                assert np.array_equal(
                    ladder.t[asof(ladder.t, T[ok] + slot * NS + delay * MS)],
                    q["ts"][ok],
                )
        ids = sec[led.m]
        timing(ladder, g, ids, forecasts, period, orders, pair)
        for name, p in forecasts.items():
            cut = P90 if period == "whole" else np.quantile(abs(p[new["dev"]]), 0.9)
            direction(ladder, g, ids, p, period, name, cut, directional, paths)
        markout(cache, g, bad, forecasts, period, ready, marks, tests, filters)
        print(period, len(ids), flush=True)
    for name, rows in [
        ("timing", orders),
        ("saving", pair),
        ("directional", directional),
        ("paths", paths),
        ("markout", marks),
        ("detector", tests),
        ("execution_filters", filters),
    ]:
        save(name, rows)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
