"""Direct forecast comparisons. Fixed hyperparameters. Never select using evaluation scores."""

import sys
from pathlib import Path

import numpy as np

from audit import NS
from features import MAIN, H, dataset, model, screens, sec, split, subset
from grid import MS, Grid, T, clear, sysinfo
from inference import contrast, metrics, save


def run(cache, target):
    gs = {v: Grid(cache, v) for v in "KPC"}
    bad = sysinfo(cache)[1]
    X, groups = dataset(gs, "KPC")
    assert np.isfinite(X.values).all()
    full = "KPC"
    ab = []
    pair = []
    runs = []
    rolling = []
    cv = []
    screens_log = []
    importance = []
    out = {}
    sample = []

    def learn(columns, tr, te, name="ridge", pred_all=False):
        x = X[columns].to_numpy()
        f = model(name).fit(x[tr], y[tr])
        return f.predict(x if pred_all else x[te]), f

    for h in H:
        y = gs[target].ret(h)
        ok = screens(gs, bad, "KPC", target, h, screens_log, str(h))
        tr, te = split(ok, h)
        sample.append(
            dict(
                h=h,
                target=target,
                usable=ok.sum(),
                train6=split(ok, h, 21600, 28800)[0].sum(),
                validation=split(ok, h, 21600, 28800)[1].sum(),
                train8=tr.sum(),
                test=te.sum(),
                purged6=(ok & (sec < 21600) & (T + h * MS >= 21600 * NS)).sum(),
                purged8=(ok & (sec < 28800) & (T + h * MS >= 28800 * NS)).sum(),
            )
        )
        t = sec[te]
        actual = y[te]
        base = {}
        add = lambda **kw: dict(target=target, h=h, **kw)
        for alg in ("ols", "ridge", "gbt"):
            cols = list(X)
            p, fit = learn(cols, tr, te, alg)
            base[alg] = p
            runs.append(add(model=alg, sample="all", **metrics(t, actual, p)))
            step = int(np.ceil(h / 1000))
            z = (t - 28800) % step == 0
            runs.append(
                add(model=alg, sample="nonoverlap", **metrics(t[z], actual[z], p[z]))
            )
            if h in MAIN:
                out[f"{h}_{alg}"] = p
                for a in range(28800, 36000, 900):
                    mask = (t >= a) & (t < a + 900)
                    rolling.append(
                        add(
                            model=alg,
                            start_s=a,
                            **metrics(t[mask], actual[mask], p[mask]),
                        )
                    )
                for start, stop in [
                    (10800, 14400),
                    (14400, 18000),
                    (18000, 21600),
                    (21600, 28800),
                ]:
                    train, val = split(ok, h, start, stop)
                    q, _ = learn(cols, train, val, alg)
                    cv.append(
                        add(
                            model=alg,
                            train_n=train.sum(),
                            valid_start=start,
                            valid_stop=stop,
                            **metrics(sec[val], y[val], q),
                        )
                    )
                if alg == "gbt":
                    xx = X.to_numpy()[te]
                    for group in sorted(set(groups.values())):
                        a = xx.copy()
                        ix = [i for i, k in enumerate(X) if groups[k] == group]
                        # Rotate the feature group by whole elapsed fractions of the ordered test sequence.
                        vals = []
                        for f in [0.25, 0.5, 0.75]:
                            a[:, ix] = np.roll(xx[:, ix], int(len(xx) * f), axis=0)
                            vals.append(
                                np.mean((actual - fit.predict(a)) ** 2)
                                - np.mean((actual - p) ** 2)
                            )
                        importance.append(
                            add(
                                group=group,
                                delta_mse=np.mean(vals),
                                min=min(vals),
                                max=max(vals),
                            )
                        )
        for alg in ("ols", "gbt"):
            pair.append(
                add(
                    family="model",
                    restricted="ridge",
                    expanded=alg,
                    **contrast(t, actual, base["ridge"], base[alg]),
                )
            )
        if h in MAIN:
            out[f"{h}_times"] = t
            out[f"{h}_y"] = actual
            bench = base["ridge"]
            marketsets = sorted(
                set(
                    [target, "KP", "KPC"]
                    + [
                        "".join(k for k in "KPC" if k in (target, v))
                        for v in "KPC"
                        if v != target
                    ]
                )
            )
            results = {}
            for mk in marketsets:
                for level in ("l1", "depth"):
                    p = (
                        bench
                        if mk == full and level == "depth"
                        else learn(subset(X, groups, mk, level), tr, te)[0]
                    )
                    results[mk, level] = p
                    runs.append(
                        add(
                            model="ridge_" + mk + "_" + level,
                            sample="all",
                            **metrics(t, actual, p),
                        )
                    )
                    out[f"{h}_{mk}_{level}"] = p
                pair.append(
                    add(
                        family="depth",
                        restricted=mk + "_l1",
                        expanded=mk + "_depth",
                        **contrast(t, actual, results[mk, "l1"], results[mk, "depth"]),
                    )
                )
            for v in "KPC":
                if v == target:
                    continue
                mk = "".join(k for k in "KPC" if k in [target, v])
                excl = full.replace(v, "")
                for level in ["l1", "depth"]:
                    for family, left, right in [
                        ("direct", target, mk),
                        ("conditional", excl, full),
                    ]:
                        a, b = results[left, level], results[right, level]
                        pair.append(
                            add(
                                family=family,
                                source=v,
                                level=level,
                                restricted=left,
                                expanded=right,
                                **contrast(t, actual, a, b),
                            )
                        )
                        if family == "conditional" and level == "depth":
                            for size in (300, 1800):
                                pair.append(
                                    add(
                                        family="block_" + str(size),
                                        source=v,
                                        level=level,
                                        restricted=left,
                                        expanded=right,
                                        **contrast(t, actual, a, b, size),
                                    )
                                )
                            z = (t - 28800) % (h // 1000) == 0
                            pair.append(
                                add(
                                    family="nonoverlap",
                                    source=v,
                                    level=level,
                                    restricted=left,
                                    expanded=right,
                                    **contrast(t[z], actual[z], a[z], b[z]),
                                )
                            )
                            for typ in ["strict", "away_from_reconnects"]:
                                if typ == "strict":
                                    clean = screens(
                                        gs,
                                        bad,
                                        "KPC",
                                        target,
                                        h,
                                        screens_log,
                                        "strict" + str(h),
                                        strict=True,
                                    )
                                    train, test = split(clean, h)
                                    p = learn(subset(X, groups, left), train, test)[0]
                                    q = learn(list(X), train, test)[0]
                                    res = contrast(sec[test], y[test], p, q)
                                else:
                                    z = clear(
                                        [
                                            (a - 60 * NS, b + 60 * NS)
                                            for a, b in gs["C"].breaks
                                        ],
                                        T[te],
                                        T[te] + h * MS,
                                    )
                                    res = contrast(t[z], actual[z], a[z], b[z])
                                pair.append(
                                    add(
                                        family=typ,
                                        source=v,
                                        level=level,
                                        restricted=left,
                                        expanded=right,
                                        **res,
                                    )
                                )
            for family in sorted(set(groups.values())):
                cols = subset(X, groups, full, drop=family)
                p = learn(cols, tr, te)[0]
                ab.append(
                    add(
                        group=family,
                        features_removed=X.shape[1] - len(cols),
                        **contrast(t, actual, p, bench),
                    )
                )
            if h == 5000:
                # Forecasts for trading require only past features. Never condition submission on future outcomes.
                for mk in (target, "KP", "KPC"):
                    p, _ = learn(subset(X, groups, mk), tr, te, pred_all=True)
                    out["live_" + mk] = p
                    assert np.allclose(p[te], results[mk, "depth"])
                out["past"] = screens(
                    gs, bad, "KPC", target, 0, screens_log, "past_only"
                )
                out["dev"] = tr
        print(target, h, te.sum(), flush=True)
    np.savez_compressed(cache / ("test_" + target + ".npz"), **out)
    for name, rows in [
        ("scores", runs),
        ("contrasts", pair),
        ("ablation", ab),
        ("importance", importance),
        ("rolling", rolling),
        ("folds", cv),
        ("filters", screens_log),
        ("splits", sample),
    ]:
        save(name + "_" + target, rows)


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2])
