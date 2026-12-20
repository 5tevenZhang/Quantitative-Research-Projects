"""No exchange times in prediction. One row per monotonic second, shifted back on the source only."""

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from audit import NS
from grid import MS, T, clear
from inference import Ledger

sec = T // NS
H = [100, 250, 500, 1000, 2000, 5000, 10000, 15000, 30000, 60000]
MAIN = (5000, 30000)
DEEP = {"multi_q", "multi_ofi", "shape", "replenishment"}


def model(name):
    if name == "gbt":
        return HistGradientBoostingRegressor(
            max_iter=100,
            max_leaf_nodes=7,
            max_depth=3,
            learning_rate=0.05,
            min_samples_leaf=128,
            max_bins=127,
            l2_regularization=10,
            random_state=17,
            early_stopping=False,
        )
    return make_pipeline(
        StandardScaler(),
        Ridge(alpha=100, solver="cholesky") if name == "ridge" else LinearRegression(),
    )


def feature(g, d=0):
    a = g.at(-d)
    m = a["mid"]
    u = a["q"]

    def f(k, back=0):
        return g.field(k, -d - back * 1000)

    def diff(k, back=1):
        return f(k) - f(k, back)

    def ret(k):
        return 1e4 * np.log(m / g.at(-d - k * 1000)["mid"])

    def slog(x):
        return np.sign(x) * np.log1p(abs(x))

    def vol(k):
        return np.maximum(0, f("volume" + str(k)))

    def flow(k):
        v = vol(k)
        return np.clip(
            np.divide(f("signed" + str(k)), v, out=np.zeros(len(T)), where=v > 1e-10),
            -1,
            1,
        )

    r = ret(1)
    rv = np.sqrt(pd.Series(r * r).rolling(10, min_periods=1).sum().to_numpy())
    # The queue-weighted midpoint and L1 microprice are the same feature.
    micro = u * a["sp"] / 2
    return dict(
        price=dict(r1=r, r5=ret(5)),
        queue=dict(q1=u, size=np.log1p(a["sz"])),
        microprice=dict(micro=micro),
        spread=dict(
            spread=a["sp"],
            bbo=np.log1p(diff("bbo_changed")),
            updates=np.log1p(diff("i")),
            changes=np.log1p(diff("price_changed")),
        ),
        freshness=dict(
            age=np.log1p(np.maximum(0, a["age"])), bbo_age=np.log1p(f("bbo_age"))
        ),
        trades=dict(
            flow5=flow(5),
            signed1=slog(f("signed1")),
            signed5=slog(f("signed5")),
            count1=np.log1p(f("count1")),
            count5=np.log1p(f("count5")),
            vol5=np.log1p(vol(5)),
        ),
        volatility=dict(rv10=rv),
        ofi=dict(o1=slog(diff("o1")), o1_5=slog(diff("o1", 5))),
        multi_q=dict(q5=f("q5"), q10=f("q10"), q25=f("q25")),
        multi_ofi={k: slog(diff(k)) for k in ["o5", "o10", "o25"]},
        shape=dict(
            slope=slog(f("slope")),
            concentration=f("conc"),
            width=f("width"),
            depth=np.log1p(f("depth")),
        ),
        replenishment=dict(add=slog(diff("add")), depletion=slog(diff("rem"))),
    )


def dataset(grids, sources, delays=None):
    delays = delays or {}
    source = "".join(s for s in "KPLC" if s in sources)
    cols = {}
    groups = {}
    for s in source:
        for family, z in feature(grids[s], delays.get(s, 0)).items():
            for name, x in z.items():
                cols[s + "_" + name] = x
                groups[s + "_" + name] = family
    for i, a in enumerate(source):
        for b in source[i + 1 :]:

            def basis(k):
                return 1e4 * np.log(
                    grids[b].at(-k * 1000 - delays.get(b, 0))["mid"]
                    / grids[a].at(-k * 1000 - delays.get(a, 0))["mid"]
                )

            value = basis(0)
            group = "cross_spot" if "C" in (a, b) else "basis"
            for k, z in [
                ("level", value),
                ("change1", value - basis(1)),
                ("change5", value - basis(5)),
            ]:
                key = a + b + "_" + k
                cols[key] = z
                groups[key] = group
    return pd.DataFrame(cols), groups


def subset(X, groups, markets, level="depth", drop=None):
    return [
        k
        for k in X
        if set(k.split("_")[0]) <= set(markets)
        and (level != "l1" or groups[k] not in DEEP)
        and groups[k] != drop
    ]


def screens(gs, bad, markets, target, h, rows, key, entry=0, strict=False, edge=False):
    # New models use full feature histories inside the information window.
    u = T + (entry + h) * MS
    l = Ledger(key, np.ones(len(T), bool), rows)
    l.add("history 11 seconds and data end", (sec >= 11) & (u < 36000 * NS))
    l.add("clock and scheduler mask", clear(bad, T - 11 * NS, u))
    for v in markets:
        g = gs[v]
        a = g.at()
        l.add(v + " session and snapshot", clear(g.breaks, T - 11 * NS, T))
        l.add(v + " current live state", a["good"])
        l.add(
            v + " source last 1.5s continuously fresh",
            clear(g.quiet, T - 1500 * MS, T) & (a["age"] <= 1000),
        )
        l.add(
            v + " features over 10s within 5s freshness", clear(g.stale, T - 10 * NS, T)
        )
    g = gs[target]
    start = g.at(entry)
    end = g.at(entry + h)
    l.add("target continuous session", clear(g.breaks, T, u))
    l.add(
        "target endpoints",
        start["good"] & end["good"] & (start["age"] <= 1000) & (end["age"] <= 1000),
    )
    if strict:
        l.add("target no interior stale interval", clear(g.quiet, T, u))
    return l.m


def split(ok, h, begin=28800, stop=36000, entry=0):
    # Labels maturing exactly on the cut are removed. Later decisions can use past public history.
    tr = ok & (T + (h + entry) * MS < begin * NS)
    te = ok & (sec >= begin) & (T + (h + entry) * MS < stop * NS)
    assert np.all(T[tr] + (h + entry) * MS < begin * NS)
    return tr, te
