"""Run a deterministic, entirely synthetic two-session fit with a reset in each session."""

import numpy as np
import pandas as pd

from features import model
from sessions import Design, folds, panel


def toy():
    rng = np.random.default_rng(141)
    parts = []
    for session in ("demo_1", "demo_2"):
        for segment in (1, 2):
            n = 1200
            t = (segment - 1) * 600000 + np.arange(n) * 500 + rng.integers(0, 40, n)
            z = rng.lognormal(size=(2, n))
            m = (
                50000
                + 200 * segment
                + np.cumsum(rng.normal(size=n) + 0.1 * np.roll(np.sign(z[0] - z[1]), 1))
            )
            parts.append(
                pd.DataFrame(
                    dict(
                        session=session,
                        segment=segment,
                        venue="synthetic",
                        instrument="TEST-USD",
                        receipt_ms=t,
                        bid=m - 0.5,
                        ask=m + 0.5,
                        bid_qty=z[0],
                        ask_qty=z[1],
                    )
                )
            )
    return pd.concat(parts, ignore_index=True)


def run():
    p = panel(toy(), Design())
    assert (p.used <= p.time).all()
    for key, g in p.groupby("session"):
        x = g[["imbalance", "past"]]
        for tr, te in folds(g.time, [720000, 960000, 1200000], 5000):
            f = model("ridge").fit(x[tr], g.y[tr])
            err = g.y[te] - f.predict(x[te])
            print(
                key,
                "synthetic training",
                tr.sum(),
                "test",
                te.sum(),
                "MSE",
                round(np.mean(err**2), 5),
            )


if __name__ == "__main__":
    run()
