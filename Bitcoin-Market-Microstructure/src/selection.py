"""Pre-print risk scores, signal-strength and side controls at fixed reference lag."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from audit import NS, frames
from grid import MS, Grid, T, asof, clear, sysinfo
from inference import Ledger, contrast, gap, save
from transfer import P90


def run(cache):
    g = Grid(cache, "K")
    _, bad = sysinfo(cache)
    d = pd.read_parquet(cache / "Kprints.parquet")
    top = pd.concat(
        list(frames(cache, "Kbook", ["t", "ask_px", "bid_px"])), ignore_index=True
    )
    m = 0.5 * (top.ask_px.values + top.bid_px.values)
    bt = top.t.values
    t = d.t.values
    i = (t - 100 * MS - 1) // NS
    j = asof(bt, t - 1)
    take = (i >= 0) & (i < 36000) & (j >= 0) & (t + 5 * NS <= bt[-1])
    i = np.clip(i, 0, 35999)
    take &= clear(g.breaks + g.stale + bad, T[i], t + 5 * NS)
    side = np.where(d.is_buyer_maker, -1.0, 1.0)
    rows = []
    contrasts = []
    log = []
    for period in ["whole", "test"]:
        whole = period == "whole"
        r = np.load(cache / ("frozen.npz" if whole else "test_K.npz"))
        live = r["ready"] if whole else r["past"]
        l = Ledger("selection_" + period, np.ones(len(t), bool), log)
        l.add(
            "earlier decision in period",
            (t >= 100 * MS + 1) & (i >= (0 if whole else 28800)),
        )
        l.add("valid path through 5s", take)
        l.add("eligible pre-print signal", live[i])
        use = l.m
        s = side[use]
        u = t[use]
        stamp = u / NS
        for h in [1, 5]:
            future = asof(bt, u + h * NS)
            true = 1e4 * s * (d.price.values[use] - m[future]) / m[j[use]]
            predictions = {}
            for name in (["frozen"] if whole else ["KP", "KPC"]):
                f = r["frozen" if whole else "live_" + name]
                cutoff = P90 if whole else np.quantile(abs(f[r["dev"]]), 0.9)
                v = f[i[use]] * s
                predictions[name] = -v
                # For a hypothetical bid or ask its adverse sign is known before the print.
                for tag, which in [
                    ("all", np.ones(len(v), bool)),
                    ("buyer", s > 0),
                    ("seller", s < 0),
                ]:
                    for label, a, b in [
                        ("aligned_opposed", v > 0, v < 0),
                        ("strong_rest", v >= cutoff, v < cutoff),
                    ]:
                        a = a & which
                        b = b & which
                        if a.sum() and b.sum():
                            est, lo, hi = gap(stamp, true, a, b)
                            rows.append(
                                dict(
                                    period=period,
                                    h=h,
                                    model=name,
                                    aggressor=tag,
                                    split=label,
                                    n=which.sum(),
                                    left=a.sum(),
                                    right=b.sum(),
                                    left_bp=true[a].mean(),
                                    right_bp=true[b].mean(),
                                    gap=est,
                                    lo=lo,
                                    hi=hi,
                                    preprint_auc=roc_auc_score(
                                        true[which] < 0, v[which]
                                    ),
                                    negative_rate=np.mean(true[which] < 0),
                                )
                            )
            if not whole and h == 5:
                contrasts.append(
                    dict(
                        h=h,
                        **contrast(stamp, true, predictions["KP"], predictions["KPC"])
                    )
                )
    save("preprint", rows)
    save("preprint_pair", contrasts)
    save("preprint_counts", log)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
