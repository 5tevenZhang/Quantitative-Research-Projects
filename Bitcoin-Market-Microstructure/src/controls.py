"""Robustness checks and the bridge to earlier top-quote execution."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from audit import NS
from baseline import frozen, predict
from execution import Ladder, sweep
from features import MAIN, dataset, model, screens, sec, split, subset
from grid import MS, Grid, T, clear, sysinfo
from inference import contrast, holm, mean_ci, save, totals
from integrity import OUT
from transfer import P90, flows, x6


def read(s):
    return pd.read_csv(OUT / (s + ".csv"))


def full(s):
    return pd.concat([read(s + "_" + v) for v in "KPC"], ignore_index=True)


def run(cache, archive):
    gs = {v: Grid(cache, v) for v in "KPC"}
    g = gs["K"]
    bad = sysinfo(cache)[1]
    m = frozen(archive)
    now = np.load(cache / "frozen.npz")
    z = now["frozen"]
    ready = now["ready"]
    y = now["y"]
    ok = now["scoreable"]
    moves = []
    t = sec[ok]
    for k, p in [("K", "P"), ("Kt", "Pt"), ("K", "L")]:
        a = Grid(cache, k)
        b = Grid(cache, p)
        sf = flows(cache, "K")
        pf = flows(cache, p[0])
        active = ok.copy()
        for grid in [a, b]:
            for shift in [0, -250]:
                q = grid.at(shift)
                active &= q["good"] & (q["age"] <= 5000)
            active &= clear(grid.trade_gaps, T - 5 * NS, T)
        s = predict(m, 5, x6(a.at(), b.at(-250), sf, pf), "ridge")
        f = predict(m, 5, x6(a.at(-250), b.at(), sf, pf), "ridge")
        u = a.field("bbo_changed") != a.field("bbo_changed", -250)
        v = b.field("bbo_changed") != b.field("bbo_changed", -250)
        # Preserve total weight of one-sided updates and equalize the two subgroups.
        left = active & u & ~v
        right = active & ~u & v
        other = active & ~(left | right)
        de = (y - f) ** 2 - (y - s) ** 2
        a0 = np.column_stack(
            [
                x
                for mask in [left, right, other]
                for x in [mask, mask * de, mask * y * y]
            ]
        )
        r = totals(sec, a0)[1]
        n = (r[:, 0] + r[:, 3]) * 0.5
        d = (r[:, 7] + n * (r[:, 1] / r[:, 0] + r[:, 4] / r[:, 3])) / (
            r[:, 8] + n * (r[:, 2] / r[:, 0] + r[:, 5] / r[:, 3])
        )
        moves.append(
            dict(
                inputs=k + p,
                spot_only=left.sum(),
                perp_only=right.sum(),
                both=(u & v & active).sum(),
                balanced=d[0],
                balanced_lo=np.quantile(d[1:], 0.025),
                balanced_hi=np.quantile(d[1:], 0.975),
                **contrast(sec[active], y[active], f[active], s[active])
            )
        )
    save("balanced_refresh", moves)
    ids = sec[
        ready
        & (sec % 10 == 0)
        & (sec + 6 < 36000)
        & clear(g.breaks + g.stale + bad, T, T + 6 * NS)
    ]
    for lag in (0, 50, 100, 250, 500, 1000):
        for i in range(6):
            a = g.at(i * 1000 + lag)
            ids = ids[a["good"][ids] & (a["age"][ids] <= 5000)]
    ladder = Ladder(cache)
    t = T[ids]
    side = np.sign(z[ids])
    a, b, _ = ladder.levels(t + 100 * MS, side)
    c, d, _ = ladder.levels(t + 5100 * MS, -side)
    X, _ = sweep(a, b, 0.001)
    Y, _ = sweep(c, d, 0.001)
    bridge = []
    for label, mask in [("all", np.ones(len(t), bool)), ("strong", abs(z[ids]) >= P90)]:
        entry = mask & (b[:, 0] >= 0.001)
        for name, use, x, e in [
            (
                "historical",
                entry,
                a[:, 0],
                c[:, 0] * (1 - side * 2e-4 * np.maximum(0, 1 - d[:, 0] / 0.001)),
            ),
            ("same_entries_L2", entry, X, Y),
            ("walk_L2", mask, X, Y),
        ]:
            usd = 0.001 * side[use] * (e[use] - x[use])
            turn = 0.001 * (x[use] + e[use])
            bridge.append(
                dict(
                    sample=label,
                    method=name,
                    n=use.sum(),
                    candidates=mask.sum(),
                    pre_fee=usd.sum(),
                    net_usd=(usd - turn * 0.0005).sum(),
                    break_even=1e4 * usd.sum() / turn.sum(),
                    avg_bp=(1e4 * usd / (0.001 * x[use])).mean(),
                )
            )
    save("size_bridge", bridge)
    # Same historical two-bp penalty with a fixed 0.001 BTC one-way order.
    i = np.repeat(ids, 2)
    side = np.tile([1, -1], len(ids))
    when = T[i, None] + 100 * MS + NS * np.arange(5)
    px, qty, j = ladder.levels(when, side[:, None])

    def touch(size, shown):
        return px[:, :, 0] * (
            1 + side[:, None] * 2e-4 * np.clip(1 - shown / size, 0, 1)
        )

    fullpx = touch(0.001, qty[:, :, 0])
    sizes = qty[:, :, 0].copy()
    for k in range(1, 5):
        sizes[:, k] -= 0.0002 * (j[:, :k] == j[:, [k]]).sum(1)
    tw = touch(0.0002, np.maximum(sizes, 0)).mean(1)
    chosen = np.where(side * z[i] >= 0, fullpx[:, 0], fullpx[:, 4])
    base = g.at()["mid"][i]
    bridge2 = []
    for key, price in [("immediate", fullpx[:, 0]), ("twap", tw)]:
        gain = (1e4 * side + 5) * (price - chosen) / base
        val, l, r = mean_ci(i, gain)
        bridge2.append(dict(base=key, orders=len(i), saving=val, lo=l, hi=r))
    save("timing_bridge", bridge2)
    # Separate multiplicity families, using the exact sign flips on elapsed-time blocks.
    a = full("contrasts")
    tables = []
    for family in ["conditional", "direct"]:
        for level in ["depth", "l1"]:
            tables.append(holm(a.query("family==@family and level==@level")))
    save("families", pd.concat(tables))
    save("ablation_adjusted", holm(full("ablation")))
    save("delay_adjusted", holm(read("conditional_delay")))
    save("detector_adjusted", holm(read("detector")))
    # Compare both Kraken inputs against all three markets at two entry offsets.
    X, groups = dataset(gs, "KPC")
    paired = []
    ledger = []
    x = X.values
    x0 = X[subset(X, groups, "KP")].values
    for target in "KP":
        for h in MAIN:
            for delay in [0, 250]:
                key = target + str(h) + "_" + str(delay)
                ok = screens(gs, bad, "KPC", target, h, ledger, key, entry=delay)
                y = gs[target].ret(h, delay)
                for begin, end in [(21600, 28800), (28800, 36000)]:
                    tr, te = split(ok, h, begin, end, delay)
                    for fit in ["ridge", "gbt"]:

                        def pred(a):
                            return model(fit).fit(a[tr], y[tr]).predict(a[te])

                        a = pred(x0)
                        b = pred(x)
                        paired.append(
                            dict(
                                target=target,
                                h=h,
                                lag=delay,
                                begin=begin,
                                estimator=fit,
                                **contrast(sec[te], y[te], a, b)
                            )
                        )
    save("model_controls", paired)
    save("control_counts", ledger)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
