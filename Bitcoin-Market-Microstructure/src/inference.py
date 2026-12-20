"""Deterministic paired time-block inference. All time arguments here use seconds."""

from functools import lru_cache
from itertools import product

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from integrity import OUT


@lru_cache(None)
def draws(n, B=3000):
    return np.random.default_rng(1701).integers(n, size=(B, n))


def totals(t, x, block=900, start=None, end=None, B=3000):
    t = np.asarray(t)
    if start is None:
        start = int(t.min() // block) * block
    if end is None:
        end = (int(t.max() // block) + 1) * block
    i = ((t - start) // block).astype(int)
    n = int(np.ceil((end - start) / block))
    assert (i >= 0).all() and (i < n).all()
    s = np.zeros((n, x.shape[1]))
    np.add.at(s, i, x)
    return s, np.vstack([s.sum(0), s[draws(n, B)].sum(1)])


def interval(x):
    q = np.nanquantile(x[1:], [0.025, 0.975])
    return x[0], *q


def mean_ci(t, x, block=900, start=None, end=None):
    if not len(x):
        return [np.nan] * 3
    s, a = totals(t, np.column_stack([np.ones(len(x)), x]), block, start, end)
    with np.errstate(invalid="ignore", divide="ignore"):
        return interval(a[:, 1] / a[:, 0])


def gap(t, x, left, right, start=None, end=None):
    if not left.sum() or not right.sum():
        return [np.nan] * 3
    a = totals(t, np.column_stack([left, x * left, right, x * right]), 900, start, end)[
        1
    ]
    with np.errstate(invalid="ignore", divide="ignore"):
        return interval(a[:, 1] / a[:, 0] - a[:, 3] / a[:, 2])


def metrics(t, y, p):
    assert np.isfinite(p + y).all() and len(y) > 2
    se = (y - p) ** 2
    s, a = totals(t, np.column_stack([np.ones(len(y)), y, p, y * y, p * p, y * p, se]))
    n, u, v, a2, b2, ab, err = a.T
    with np.errstate(invalid="ignore", divide="ignore"):
        cor = (ab - u * v / n) / np.sqrt((a2 - u * u / n) * (b2 - v * v / n))
        r = 1 - err / a2
    nz = y != 0
    sl, it = np.polyfit(p, y, 1) if p.std() > 0 else (np.nan, np.nan)
    o = dict(
        n=len(y),
        blocks=len(s),
        nonzero=nz.sum(),
        rank_ic=spearmanr(y, p).statistic,
        accuracy=(np.sign(p[nz]) == np.sign(y[nz])).mean(),
        slope=sl,
        intercept=it,
        bias=np.mean(p - y),
        signed_bp=np.mean(y * np.sign(p)),
    )
    for key, m in [("ic", cor), ("r2", r), ("mse", err / n)]:
        o[key], o[key + "_lo"], o[key + "_hi"] = interval(m)
    return o


def contrast(t, y, a, b, block=900):
    # A is the restricted model. A positive result favors the added information in B.
    loss = (y - a) ** 2
    delta = loss - (y - b) ** 2
    s, r = totals(t, np.column_stack([np.ones(len(y)), loss, delta, y * y]), block)
    d = dict(n=len(y), blocks=len(s), positive_blocks=(s[:, 2] > 0).sum())
    for k, v in [
        ("delta_mse", r[:, 2] / r[:, 0]),
        ("gain_pct", 100 * r[:, 2] / r[:, 1]),
        ("delta_r2", r[:, 2] / r[:, 3]),
    ]:
        d[k], d[k + "_lo"], d[k + "_hi"] = interval(v)
    if len(s) <= 12:
        v = s[:, 2]
        flips = np.asarray(list(product([-1, 1], repeat=len(s))))
        d["p_sign"] = np.mean(abs(flips @ v) >= abs(v.sum()) - 1e-10)
    return d


def holm(d):
    p = d.p_sign.to_numpy()
    i = np.argsort(p)
    adj = np.empty(len(p))
    adj[i] = np.minimum(1, np.maximum.accumulate(p[i] * np.arange(len(p), 0, -1)))
    return d.assign(p_holm=adj)


def save(name, rows):
    d = pd.DataFrame(rows)
    d.to_csv(OUT / (name + ".csv"), index=False, float_format="%.12g")
    return d


class Ledger:
    def __init__(self, tag, base, rows):
        self.tag = tag
        self.m = np.array(base, dtype=bool)
        self.rows = rows
        self.add("eligible grid", self.m)

    def add(self, rule, ok):
        n = self.m.sum()
        self.m &= ok
        self.rows.append(
            dict(
                experiment=self.tag,
                step=rule,
                before=n,
                removed=n - self.m.sum(),
                remaining=self.m.sum(),
            )
        )
        return self.m
