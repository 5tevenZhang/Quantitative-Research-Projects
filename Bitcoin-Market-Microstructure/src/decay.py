"""Measure decay under delayed entry and exit for fixed and refitted forecasts."""

import sys
from pathlib import Path

import numpy as np

from audit import NS
from features import feature, sec
from grid import SHIFT, Grid, T, clear, sysinfo
from inference import Ledger, interval, save, totals
from transfer import P90

D = np.array(SHIFT)


def half(curve, x=D):
    """First bracket where the sample mean reaches half its own zero-delay value."""
    if not np.isfinite(curve[0]) or curve[0] <= 0:
        return np.nan
    hit = np.flatnonzero(curve <= curve[0] / 2)
    if not len(hit):
        return np.nan
    i = hit[0]
    return x[i - 1] + (x[i] - x[i - 1]) * (curve[i - 1] - curve[0] / 2) / (
        curve[i - 1] - curve[i]
    )


def fit_decay(A, flex):
    """Least squares with positive half-life. Anchor amplitude to each resample's mean at zero."""
    h = np.full(len(A), 650.0)
    shape = np.ones_like(h)

    # Parallel pattern search in log coordinates. No extrapolation of empirical crossing.
    def loss(t, k):
        y = A[:, [0]] * np.exp(-np.log(2) * (D[None, :] / t[:, None]) ** k[:, None])
        return np.mean((A - y) ** 2, axis=1)

    for step in [
        0.5,
        0.5,
        0.5,
        0.5,
        0.25,
        0.125,
        0.0625,
        0.03125,
        0.015625,
        0.0078125,
        0.00390625,
        0.001953125,
        0.0009765625,
    ]:
        best = loss(h, shape)
        base = h.copy()
        power = shape.copy()
        for a in [-1, 0, 1]:
            for b in ([-1, 0, 1] if flex else [0]):
                if a == b == 0:
                    continue
                t = np.clip(base * np.exp(a * step), 10, 5000)
                k = np.clip(power * np.exp(b * step), 0.2, 3)
                new = loss(t, k)
                ok = new < best
                best[ok] = new[ok]
                h[ok] = t[ok]
                shape[ok] = k[ok]
    return h, shape, np.sqrt(loss(h, shape))


def run(cache):
    _, bad = sysinfo(cache)
    ledger = []
    fits = []
    lines = []
    cost = []
    for name in ["frozen", "K", "P", "C"]:
        v = "K" if name == "frozen" else name
        g = Grid(cache, v)
        frozen = name == "frozen"
        preds = np.load(cache / ("frozen.npz" if frozen else "test_" + v + ".npz"))
        p = preds["frozen" if frozen else "live_KPC"]
        tr = (sec < 21600) if frozen else preds["dev"]
        ready = preds["ready"] if frozen else preds["past"] & (sec >= 28800)
        threshold = P90 if frozen else np.quantile(np.abs(p[tr]), 0.9)
        side = np.sign(p)
        L = Ledger(name, ready, ledger)
        L.add("seven seconds remain", sec + 7 < 36000)
        L.add("clock and scheduler", clear(bad, T, T + 7 * NS))
        L.add("venue book continuity", clear(g.breaks + g.stale, T, T + 7 * NS))
        m = []
        gross = []
        ratio = []
        shown = []
        for d in SHIFT:
            a, b = g.at(d), g.at(d + 5000)
            L.add(
                str(d) + " ms live endpoints",
                a["good"] & b["good"] & (a["age"] <= 5000) & (b["age"] <= 5000),
            )
            m.append(side * 1e4 * np.log(b["mid"] / a["mid"]))
            entry = np.where(side > 0, g.field("ask_px", d), g.field("bid_px", d))
            exit_ = np.where(
                side > 0, g.field("bid_px", d + 5000), g.field("ask_px", d + 5000)
            )
            shown.append(
                np.minimum(
                    np.where(side > 0, g.field("ask_qty", d), g.field("bid_qty", d)),
                    np.where(
                        side > 0,
                        g.field("bid_qty", d + 5000),
                        g.field("ask_qty", d + 5000),
                    ),
                )
            )
            gross.append(1e4 * side * (exit_ - entry) / a["mid"])
            ratio.append((entry + exit_) / a["mid"])
        M = np.array(m).T
        G = np.array(gross).T
        R = np.array(ratio).T
        Q = np.array(shown).T
        ok = L.m
        groups = [
            ("all", "all", ok, 0),
            ("strength", "strong", ok & (abs(p) >= threshold), threshold),
            ("strength", "weaker", ok & (abs(p) < threshold), threshold),
        ]
        # Regimes are descriptive. First six hours determine the frozen-series condition cutoffs.
        regimes = {
            "volatility": feature(g)["volatility"]["rv10"],
            "touch_size": g.at()["sz"],
            "spread": g.at()["sp"],
            "depth25": g.field("depth"),
            "intensity": g.field("count5"),
        }
        for var, z in regimes.items():
            cutoff = np.median(z[tr])
            for label, reg in [("low", z <= cutoff), ("high", z > cutoff)]:
                groups.append((var, label, ok & reg, cutoff))
        for group, cat, take, cut in groups:
            if not take.any():
                continue
            tag = dict(
                series=name,
                group=group,
                category=cat,
                threshold=cut,
                n=int(take.sum()),
                positive=int((p[take] > 0).sum()),
            )
            n = take.sum()
            start = 0 if frozen else 28800
            _, a = totals(
                sec[take],
                np.column_stack([np.ones(n), M[take], G[take], R[take]]),
                900,
                start,
                36000,
                2000,
            )
            with np.errstate(invalid="ignore", divide="ignore"):
                curves = a[:, 1:10] / a[:, [0]]
                gross = a[:, 10:19] / a[:, [0]]
                ratios = a[:, 19:28] / a[:, [0]]
            for method in ["empirical", "exponential", "stretched"]:
                if method == "empirical":
                    h = np.array([half(c) for c in curves])
                    power = rmse = np.nan
                else:
                    h, k, e = fit_decay(curves, method == "stretched")
                    h[~(curves[:, 0] > 0)] = np.nan
                    power = k[0]
                    rmse = e[0]
                resolved = np.isfinite(h[1:]).mean()
                lo, hi = (
                    np.nanquantile(h[1:], [0.025, 0.975])
                    if resolved > 0
                    else (np.nan, np.nan)
                )
                fits.append(
                    dict(
                        **tag,
                        method=method,
                        half_ms=h[0],
                        lo=lo,
                        hi=hi,
                        resolved=resolved,
                        shape=power,
                        rmse=rmse
                    )
                )
            for i, d in enumerate(SHIFT):
                a0, lo, hi = interval(curves[:, i])
                b0, l, r = interval(gross[:, i])
                cap, cl, ch = interval(gross[:, i] / ratios[:, i])
                lines.append(
                    dict(
                        **tag,
                        ms=d,
                        move=a0,
                        lo=lo,
                        hi=hi,
                        quoted=b0,
                        quoted_lo=l,
                        quoted_hi=r,
                        break_even=cap,
                        fee_lo=cl,
                        fee_hi=ch,
                        displayed_share=(Q[take, i] >= 0.001).mean()
                    )
                )
                if cat in ("strong", "all"):
                    for fee in [0, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5]:
                        net, l, r = interval(gross[:, i] - fee * ratios[:, i])
                        cost.append(dict(**tag, ms=d, fee=fee, net_bp=net, lo=l, hi=r))
        print(name, ok.sum(), threshold, flush=True)
    save("half_life", fits)
    save("decay", lines)
    save("quoted_costs", cost)
    save("decay_filters", ledger)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
