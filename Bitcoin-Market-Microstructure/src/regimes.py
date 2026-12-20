"""Development correlations and out-of-sample performance conditional on market state."""

import sys
from pathlib import Path

import numpy as np

from features import MAIN, dataset, screens, sec, split
from grid import Grid, sysinfo
from inference import contrast, metrics, save


def run(cache):
    markets = {v: Grid(cache, v) for v in "KPC"}
    bad = sysinfo(cache)[1]
    x, groups = dataset(markets, "KPC")
    scores = []
    pairs = []
    for v in markets:
        with np.load(cache / f"test_{v}.npz") as d:
            for h in MAIN:
                ok = screens(markets, bad, "KPC", v, h, [], "market")
                tr, te = split(ok, h)
                get = lambda name: d[f"{h}_{name}"]
                t = sec[te]
                np.testing.assert_array_equal(get("times"), t)
                if v == "K" and h == 5000:
                    dev = split(ok, h, 21600, 28800)[0]
                    cor = x.loc[dev].corr()
                    p = (
                        cor.where(np.triu(np.ones_like(cor), 1).astype(bool))
                        .stack()
                        .rename("rho")
                        .reset_index()
                    )
                    p.columns = ["feature_a", "feature_b", "rho"]
                    p = p.assign(
                        n=dev.sum(),
                        family_a=p.feature_a.map(groups),
                        family_b=p.feature_b.map(groups),
                    )
                    save(
                        "correlations",
                        p.sort_values("rho", key=lambda s: -s.abs()).head(60),
                    )
                for field in ("rv10", "depth", "spread", "count5", "size"):
                    z = x[v + "_" + field].values
                    cutoff = np.median(z[tr])
                    for side, mask in [
                        ("lower", z[te] <= cutoff),
                        ("upper", z[te] > cutoff),
                    ]:
                        if mask.sum() < 10:
                            continue
                        meta = dict(
                            target=v,
                            h=h,
                            state=field,
                            cutoff=cutoff,
                            side=side,
                            training_n=tr.sum(),
                        )
                        y = get("y")[mask]
                        for model in ("ridge", "gbt"):
                            scores.append(
                                dict(
                                    **meta,
                                    model=model,
                                    **metrics(t[mask], y, get(model)[mask]),
                                )
                            )
                        if v in "KP":
                            pairs.append(
                                dict(
                                    **meta,
                                    **contrast(
                                        t[mask],
                                        y,
                                        get("KP_depth")[mask],
                                        get("KPC_depth")[mask],
                                    ),
                                )
                            )
    save("regime_forecasts", scores)
    save("regime_value", pairs)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
