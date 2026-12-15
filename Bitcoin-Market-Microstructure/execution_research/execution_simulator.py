"""Historical replay on local receipt times. No exchange connections or order routing."""

import json, hashlib
from pathlib import Path
import numpy as np
import pandas as pd
from capture import US, START, SPLIT, EXT
from transaction_costs import (
    Q,
    FEE,
    STRESS,
    BPS,
    touch,
    sweep,
    shortfall,
    round_trip,
    drawdown,
)

# The thresholds were estimated from the original 77,271 out-of-fold tree forecasts.
P90 = 1.4126859889915038
P99 = 2.770891552493567
DELAYS = [0, 10, 25, 50, 100, 250, 500, 1000, 2000]
PRIMARY = 100
BLOCK = 900 * US
NBOOT = 5000
ROOT = Path(__file__).resolve().parent


def estimate(t, x, begin, end):
    """Elapsed-time block bootstrap of a weighted-by-observation mean."""
    x = np.asarray(x, dtype=float)
    t = np.asarray(t, dtype=np.int64)
    if not len(x):
        return (np.nan,) * 3
    a = (t - begin) // BLOCK
    n = (end - begin + BLOCK - 1) // BLOCK
    assert np.all((a >= 0) & (a < n) & np.isfinite(x))
    count = np.bincount(a, minlength=n)
    total = np.bincount(a, weights=x, minlength=n)
    rng = np.random.default_rng(1701)
    picks = rng.integers(n, size=(NBOOT, n))
    den = count[picks].sum(1)
    num = total[picks].sum(1)
    lo, hi = np.quantile(num[den > 0] / den[den > 0], [0.025, 0.975])
    return x.mean(), lo, hi


def verify_legacy(d):
    ref = json.loads((ROOT / "legacy_check.json").read_text())
    idx = np.concatenate(
        [
            np.arange(start, stop + 1, US, dtype="<i8")
            for start, stop in ref["ranges_inclusive_us"]
        ]
    )
    p = d.set_index("t_us").loc[idx, "prediction"].to_numpy(dtype="<f8")
    sha = hashlib.sha256(idx.tobytes() + p.tobytes()).hexdigest()
    if sha != ref["forecast_digest"]:
        raise ValueError("Rebuilt predictions differ from the historical reference.")
    return len(idx)


def forecast_stats(tag, d, end):
    a = d[d.actual.notna() & (d.t_us + 5 * US < end)]
    y, p = a.actual, a.prediction
    return dict(
        period=tag,
        eligible=len(a),
        ic=y.corr(p),
        r2_zero=1 - ((y - p) ** 2).sum() / (y**2).sum(),
        rmse_bp=np.sqrt(((y - p) ** 2).mean()),
        positive_share=(p > 0).mean(),
        bias_bp=(p - y).mean(),
        mean_pred_bp=p.mean(),
        mean_return_bp=y.mean(),
        median_spread_bp=a.spread.median(),
    )


def study_latency(tag, d, b, begin, end):
    # Require uninterrupted, usable observed spot quotes through the longest shift.
    # Use one common sample for all shifts. No future screen enters a trading rule.
    t = d.t_us.to_numpy()
    p = d.prediction.to_numpy()
    side = np.sign(p)
    idx, conn = b.at(t[:, None] + US * np.arange(8))
    ok = (t + 7 * US < end) & (conn[:, 0] > 0) & (conn == conn[:, 0:1]).all(axis=1)
    pairs = {}
    for delay in DELAYS:
        i, ei = b.at(t + delay * 1000)
        j, ej = b.at(t + delay * 1000 + 5 * US)
        ok &= (ei == conn[:, 0]) & (ej == ei)
        pairs[delay] = i, j
    rows = []
    for rule, cut in [("all", 0), ("p90", P90), ("p99", P99)]:
        take = ok & (np.abs(p) >= cut)
        for delay, (i, j) in pairs.items():
            move = side * BPS * np.log(b.mid[j] / b.mid[i])
            enter, qe = touch(b, i, side)
            exit, qx = touch(b, j, -side)
            # Currency P&L divided by entry mid for comparability, before fees.
            cross = side * BPS * (exit - enter) / b.mid[i]
            avail = take & (qe >= Q) & (qx >= Q)
            mean, lo, hi = estimate(t[take], move[take], begin, end)
            rows.append(
                dict(
                    period=tag,
                    rule=rule,
                    delay_ms=delay,
                    n=take.sum(),
                    signed_mid_bp=mean,
                    low_bp=lo,
                    high_bp=hi,
                    touch_gross_bp=cross[take].mean(),
                    displayed_n=avail.sum(),
                    displayed_gross_bp=cross[avail].mean() if avail.any() else np.nan,
                )
            )
    return rows


def policies(p, side, random):
    # 0 and 4 denote release slots in seconds. The sign is fixed at arrival.
    return dict(
        immediate=np.zeros(len(p), int),
        random=random,
        signal=np.where(side * p >= 0, 0, 4),
    )


def twap_prices(px, depth, ix, side, qty, stress):
    """Equal children. Do not reuse size on an unchanged receipt."""
    child = qty / px.shape[1]
    available = np.empty_like(depth)
    for k in range(px.shape[1]):
        earlier = (ix[:, :k] == ix[:, [k]]).sum(axis=1)
        available[:, k] = np.maximum(0, depth[:, k] - child * earlier)
    return sweep(px, available, side[:, None], child, stress).mean(axis=1), (
        available >= child
    ).all(axis=1)


def orders(tag, d, b, begin, end):
    # Both counterfactual sides at each arrival, irrespective of the forecast.
    # Parent arrivals are ten seconds apart. Delays through one second keep the
    # final planned slice within five seconds of the decision.
    a = d[(d.t_us % (10 * US) == 0) & (d.t_us + 5 * US < end)]
    t = np.repeat(a.t_us.to_numpy(), 2)
    p = np.repeat(a.prediction.to_numpy(), 2)
    side = np.tile([1, -1], len(a))
    mid = np.repeat(a.mid.to_numpy(), 2)
    rand = np.random.default_rng(71).integers(0, 5, size=len(t))
    plans = policies(p, side, rand)
    rows = []
    paired = []
    stress_rows = []
    sides = []
    ar = np.arange(len(t))
    for lag in DELAYS[:-1]:
        i, e = b.at(t[:, None] + US * np.arange(5) + 1000 * lag)
        _, e0 = b.at(t)
        good = (e0 > 0) & (e == e0[:, None]).all(axis=1)
        px, q = touch(b, i, side[:, None])
        for size in ([0.0005, Q, 0.01] if lag == PRIMARY else [Q]):
            for shock in ([0.0, STRESS, 10.0] if lag == PRIMARY else [STRESS]):
                costs = {}
                can = {}
                for name, k in plans.items():
                    price = sweep(px[ar, k], q[ar, k], side, size, shock)
                    costs[name] = shortfall(price, mid, side, FEE)
                    can[name] = q[ar, k] >= size
                price, can["twap"] = twap_prices(px, q, i, side, size, shock)
                costs["twap"] = shortfall(price, mid, side, FEE)
                common = good & np.logical_and.reduce(list(can.values()))
                saving = costs["immediate"] - costs["signal"]
                m, lo, hi = estimate(t[good], saving[good], begin, end)
                stress_rows.append(
                    dict(
                        period=tag,
                        lag_ms=lag,
                        size_btc=size,
                        extra_bp=shock,
                        n=good.sum(),
                        saving_bp=m,
                        low_bp=lo,
                        high_bp=hi,
                        displayed_all_n=common.sum(),
                        displayed_all_saving_bp=saving[common].mean(),
                    )
                )
                if size != Q or shock != STRESS:
                    continue
                for name, c in costs.items():
                    u, v, w = estimate(
                        t[good], (costs["immediate"] - c)[good], begin, end
                    )
                    rows.append(
                        dict(
                            period=tag,
                            lag_ms=lag,
                            method=name,
                            scheduled=len(t),
                            n=good.sum(),
                            fully_displayed_share=can[name][good].mean(),
                            cost_bp=c[good].mean(),
                            p95_cost_bp=np.quantile(c[good], 0.95),
                            saving_bp=u,
                            low_bp=v,
                            high_bp=w,
                            common_cost_bp=c[common].mean(),
                            mean_release_s=(
                                plans[name][good].mean() if name != "twap" else 2.0
                            ),
                        )
                    )
                    if name != "signal":
                        u, v, w = estimate(
                            t[good], (c - costs["signal"])[good], begin, end
                        )
                        paired.append(
                            dict(
                                period=tag,
                                lag_ms=lag,
                                benchmark=name,
                                n=good.sum(),
                                saving_bp=u,
                                low_bp=v,
                                high_bp=w,
                            )
                        )
                for sign in [1, -1]:
                    use = good & (side == sign)
                    u, v, w = estimate(t[use], saving[use], begin, end)
                    sides.append(
                        dict(
                            period=tag,
                            lag_ms=lag,
                            side="buy" if sign == 1 else "sell",
                            n=use.sum(),
                            deferred_share=(plans["signal"][use] > 0).mean(),
                            saving_bp=u,
                            low_bp=v,
                            high_bp=w,
                        )
                    )
    return rows, paired, stress_rows, sides


def summarize_trades(t, gross, fees, entry, exit, side, begin, end, duration):
    """Cash P&L relative to idle inventory, with zero-return time blocks included."""
    pnl = gross - fees
    n = int((end - begin + BLOCK - 1) // BLOCK)
    groups = (t - begin) // BLOCK
    # Use only complete 15-minute blocks for unannualized Sharpe.
    full = (end - begin) // BLOCK
    cash = np.bincount(groups, weights=pnl, minlength=n)[:full]
    sr = (
        cash.mean() / cash.std(ddof=1)
        if len(cash) > 1 and cash.std(ddof=1) > 0
        else np.nan
    )
    value = Q * entry.sum()
    losses = -pnl[pnl < 0].sum()
    turnover = Q * (entry + exit).sum()
    mean, lo, hi = estimate(t, pnl * BPS / (Q * entry), begin, end)
    return dict(
        trades=len(t),
        longs=(side > 0).sum(),
        gross_usd=gross.sum(),
        fee_usd=fees.sum(),
        net_usd=pnl.sum(),
        turnover_usd=turnover,
        turnover_x=turnover / 1000,
        gross_bp=BPS * gross.sum() / value if value else np.nan,
        mean_net_bp=mean,
        low_bp=lo,
        high_bp=hi,
        fee_capacity_bp_per_side=BPS * gross.sum() / turnover if turnover else np.nan,
        drawdown_usd=drawdown(pnl),
        win_share=(pnl > 0).mean() if len(t) else np.nan,
        profit_factor=pnl[pnl > 0].sum() / losses if losses else np.nan,
        mean_usd=pnl.mean() if len(pnl) else np.nan,
        sharpe_15min=sr,
        time_in_market=duration.sum() / (end - begin),
        complete_blocks=full,
    )


def strategy(tag, d, b, begin, end):
    # Five seconds in the position, one possible trade every ten seconds.
    # Skip if the entry is not displayed. Never screen on future exit size.
    a = d[(d.t_us % (10 * US) == 0) & (d.t_us + 7 * US < end)]
    t = a.t_us.to_numpy()
    p = a.prediction.to_numpy()
    side = np.sign(p)
    _, e0 = b.at(t)
    rows = []
    paths = []
    for lag in DELAYS:
        i, ei = b.at(t + lag * 1000)
        j, ej = b.at(t + lag * 1000 + 5 * US)
        ent, amount = touch(b, i, side)
        scheduled = t + lag * 1000 + 5 * US
        done = scheduled.copy()
        disrupted = ej != ei
        # For a live order, use the available quote on schedule even if the
        # connection changed. If offline, liquidate at the first usable receipt.
        for k in np.flatnonzero((ej == 0) & (ei > 0)):
            r = np.searchsorted(b.t, scheduled[k], side="left")
            while r < len(b.t) and b.t[r] < end:
                stamp = b.t[r]
                ji, ep = b.at(np.array([stamp]))
                if ep[0]:
                    done[k] = stamp
                    j[k] = ji[0]
                    ej[k] = ep[0]
                    break
                r += 1
        raw, depth = touch(b, j, -side)
        for name, cut in [("all", 0), ("p90", P90), ("p99", P99)]:
            eligible = (np.abs(p) >= cut) & (side != 0)
            opened = eligible & (e0 > 0) & (ei == e0) & (amount >= Q)
            for k in np.flatnonzero(opened & (done >= t + lag * 1000 + 10 * US)):
                if opened[k]:
                    opened[(t > t[k]) & (t + lag * 1000 <= done[k])] = False
            counted = opened & (ej != 0)
            if (opened & ~counted).any():
                raise ValueError("Open position at end of period")
            for shock in ([0.0, STRESS, 10.0] if lag == PRIMARY else [STRESS]):
                exit = sweep(raw, depth, -side, Q, shock)
                ee = ent[counted]
                ex = exit[counted]
                direction = side[counted]
                when = t[counted]
                gross = round_trip(ee, ex, direction, Q, 0.0)
                for fee in [0.0, 0.1, 1.0, 5.0, 10.0]:
                    fees = Q * (ee + ex) * fee / BPS
                    values = summarize_trades(
                        when,
                        gross,
                        fees,
                        ee,
                        ex,
                        direction,
                        begin,
                        end,
                        (done - t - lag * 1000)[counted],
                    )
                    rows.append(
                        dict(
                            period=tag,
                            lag_ms=lag,
                            rule=name,
                            fee_bp_side=fee,
                            extra_bp=shock,
                            candidates=eligible.sum(),
                            skipped_entry=(eligible & ~opened).sum(),
                            connection_or_stale_exit=(counted & disrupted).sum(),
                            delayed_exit=(counted & (done > scheduled)).sum(),
                            undersized_exit=(counted & (depth < Q)).sum(),
                            **values
                        )
                    )
                    if (
                        lag == PRIMARY
                        and shock == STRESS
                        and name in ("all", "p90")
                        and fee in (0.0, 5.0)
                    ):
                        for k in range(int(np.ceil((end - begin) / BLOCK))):
                            pnl = (gross - fees)[when < begin + (k + 1) * BLOCK]
                            paths.append(
                                dict(
                                    period=tag,
                                    rule=name,
                                    fee_bp_side=fee,
                                    block=k + 1,
                                    hours=min((k + 1) * BLOCK, end - begin)
                                    / (3600 * US),
                                    net_usd=pnl.sum(),
                                )
                            )
    return rows, paths


def passive(tag, d, b, trades, begin, end):
    """Public prints are observations, never simulated passive fills."""
    u = trades.t
    a = (u >= begin) & (u + 5 * US < end)
    u = u[a]
    price = trades.price[a]
    qty = trades.qty[a]
    sign = trades.sign[a]
    # The reference midpoint excludes all quote changes tied with the print.
    prev, ep = b.at(u - 1)
    later = {}
    good = ep > 0
    for h in [1, 5]:
        later[h], e = b.at(u + h * US)
        good &= e == ep
    p = d.prediction.to_numpy()
    times = d.t_us.to_numpy()
    rows = []
    contrasts = []
    exposure = []
    by_sign = []
    within = []
    for delay in [0, 50, 100, 250, 500, 1000]:
        t = u - 1 - delay * 1000
        ix = np.searchsorted(times, t, "right") - 1
        ready = good & (ix >= 0) & (t - times[ix] < US)
        # Require a live spot book across the decision and the print.
        _, start_ep = b.at(times[ix])
        ready &= start_ep == ep
        score = sign * p[ix]  # positive if taker direction agrees with forecast
        groups = {
            "all": ready,
            "flagged": ready & (score >= P90),
            "other": ready & (score < P90),
            "opposite_strong": ready & (score <= -P90),
            "aligned": ready & (score > 0),
            "opposed": ready & (score < 0),
        }
        # Equal weight per forecast and side. This is a hypothetical share of quote decisions.
        exposure.append(
            dict(
                period=tag,
                lag_ms=delay,
                available_prints=len(u),
                scored_prints=ready.sum(),
                fraction_prints_flagged=groups["flagged"].sum() / ready.sum(),
                flagged_btc=qty[groups["flagged"]].sum(),
                scored_btc=qty[ready].sum(),
                quote_side_share=(np.abs(p) >= P90).mean() / 2,
                ask_flags=(p >= P90).sum(),
                bid_flags=(p <= -P90).sum(),
            )
        )
        for h, j in later.items():
            # For a buyer-initiated print, the passive seller gains price minus future midpoint.
            edge = BPS * sign * (price - b.mid[prev]) / b.mid[prev]
            adverse = BPS * sign * (b.mid[j] - b.mid[prev]) / b.mid[prev]
            mark = edge - adverse
            for name, mask in groups.items():
                avg, lo, hi = estimate(u[mask], mark[mask], begin, end)
                rows.append(
                    dict(
                        period=tag,
                        lag_ms=delay,
                        horizon_s=h,
                        group=name,
                        n=mask.sum(),
                        qty_btc=qty[mask].sum(),
                        pretrade_edge_bp=edge[mask].mean(),
                        adverse_move_bp=adverse[mask].mean(),
                        maker_markout_bp=avg,
                        low_bp=lo,
                        high_bp=hi,
                        volume_weighted_bp=np.average(mark[mask], weights=qty[mask]),
                        taker_buy_share=(sign[mask] > 0).mean(),
                    )
                )
            # One observation per decision second if both taker sides printed.
            if h == 5:

                def grouped(mask):
                    vals = np.bincount(ix[mask], weights=mark[mask], minlength=len(p))
                    n = np.bincount(ix[mask], minlength=len(p))
                    return np.divide(vals, n, out=np.full(len(p), np.nan), where=n > 0)

                left = grouped(groups["aligned"])
                right = grouped(groups["opposed"])
                both = np.isfinite(left) & np.isfinite(right)
                u0, lo, hi = estimate(times[both], (left - right)[both], begin, end)
                within.append(
                    dict(
                        period=tag,
                        lag_ms=delay,
                        paired_seconds=both.sum(),
                        aligned=left[both].mean(),
                        opposed=right[both].mean(),
                        difference=u0,
                        low_bp=lo,
                        high_bp=hi,
                    )
                )
            for label, sub in [
                ("both", True),
                ("passive_ask", sign > 0),
                ("passive_bid", sign < 0),
            ]:
                ma = groups["aligned"] & sub
                mo = groups["opposed"] & sub
                lo, hi = paired_difference(u[ma], mark[ma], u[mo], mark[mo], begin, end)
                by_sign.append(
                    dict(
                        period=tag,
                        lag_ms=delay,
                        horizon_s=h,
                        side=label,
                        aligned_n=ma.sum(),
                        opposed_n=mo.sum(),
                        aligned=mark[ma].mean(),
                        opposed=mark[mo].mean(),
                        difference=mark[ma].mean() - mark[mo].mean(),
                        low_bp=lo,
                        high_bp=hi,
                    )
                )
                m = groups["flagged"] & sub
                z = groups["other"] & sub
                first, other = mark[m], mark[z]
                lo, hi = paired_difference(u[m], first, u[z], other, begin, end)
                contrasts.append(
                    dict(
                        period=tag,
                        lag_ms=delay,
                        horizon_s=h,
                        side=label,
                        flagged_n=len(first),
                        other_n=len(other),
                        flagged_bp=first.mean(),
                        other_bp=other.mean(),
                        flagged_minus_other_bp=first.mean() - other.mean(),
                        low_bp=lo,
                        high_bp=hi,
                    )
                )
    return rows, contrasts, exposure, by_sign, within


def paired_difference(t1, x, t2, y, begin, end):
    """Joint 15-minute draws preserve dependence between print groups."""
    n = (end - begin + BLOCK - 1) // BLOCK
    samples = np.random.default_rng(1701).integers(n, size=(NBOOT, n))

    def avg(t, v):
        bins = (t - begin) // BLOCK
        num = np.bincount(bins, weights=v, minlength=n)[samples].sum(axis=1)
        den = np.bincount(bins, minlength=n)[samples].sum(axis=1)
        return np.divide(num, den, out=np.full(NBOOT, np.nan), where=den > 0)

    diff = avg(t1, x) - avg(t2, y)
    return np.nanquantile(diff, [0.025, 0.975])


def evaluate(d, book, trades, end, out):
    n = verify_legacy(d)
    print("Matched", n, "original five-second forecasts.")
    tables = {}
    for tag, begin, stop in [("original", SPLIT, EXT), ("extension", EXT, end)]:
        subset = d[(d.t_us >= begin) & (d.t_us < stop)]
        tables.setdefault("forecasts", []).append(forecast_stats(tag, subset, stop))
        tables.setdefault("latency", []).extend(
            study_latency(tag, subset, book, begin, stop)
        )
        for names, rows in [
            (
                ["timing", "benchmarks", "depth", "sides"],
                orders(tag, subset, book, begin, stop),
            ),
            (["directional", "pnl"], strategy(tag, subset, book, begin, stop)),
            (
                [
                    "passive",
                    "passive_contrast",
                    "exposure",
                    "alignment",
                    "within_second",
                ],
                passive(tag, subset, book, trades, begin, stop),
            ),
        ]:
            for name, values in zip(names, rows):
                tables.setdefault(name, []).extend(values)
    for key, table in tables.items():
        pd.DataFrame(table).to_csv(
            out / (key + ".csv"), index=False, float_format="%.12g"
        )
