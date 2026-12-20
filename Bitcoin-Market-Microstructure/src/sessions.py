"""Small panel adapter for independent receipt-time intervals and arbitrary horizons.

One partition must represent a continuous, validated segment. Call with a new
segment after a reset, invalid path or disconnect, even within one recording.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Design:
    horizon_ms: int = 5000
    step_ms: int = 1000
    max_age_ms: int = 1000
    lookback_ms: int = 1000

    def __post_init__(self):
        if min(vars(self).values()) <= 0:
            raise ValueError("positive millisecond intervals required")


def panel(frame, design=Design()):
    """Prioritise stable receipt order on ties and never borrow across partitions."""
    rows = []
    for key, g in frame.groupby(
        ["session", "segment", "venue", "instrument"], sort=False, dropna=False
    ):
        t = g.receipt_ms.to_numpy(dtype=np.int64)
        if any(pd.isna(k) for k in key) or (np.diff(t) < 0).any():
            raise ValueError("missing key or receipt inversion")
        a, b, qa, qb = [
            g[c].to_numpy(dtype=float) for c in ["ask", "bid", "ask_qty", "bid_qty"]
        ]
        if not np.all(
            np.isfinite(a + b + qa + qb) & (a > b) & (b > 0) & (qa > 0) & (qb > 0)
        ):
            raise ValueError("invalid book")
        # Split again at long quiet spells, even if the caller did not mark a reset.
        for j, k in enumerate(
            np.split(
                np.arange(len(g)), np.flatnonzero(np.diff(t) > design.max_age_ms) + 1
            )
        ):
            times = t[k]
            s = np.arange(
                times[0] + design.lookback_ms,
                times[-1] - design.horizon_ms + 1,
                design.step_ms,
                dtype=np.int64,
            )
            if not len(s):
                continue

            def lookup(q):
                return k[np.searchsorted(times, q, side="right") - 1]

            i = lookup(s)
            m = (a + b) / 2
            rows.append(
                pd.DataFrame(
                    dict(
                        session=key[0],
                        segment=key[1],
                        venue=key[2],
                        instrument=key[3],
                        span=j,
                        time=s,
                        used=t[i],
                        imbalance=(qb[i] - qa[i]) / (qa[i] + qb[i]),
                        past=1e4 * np.log(m[i] / m[lookup(s - design.lookback_ms)]),
                        y=1e4 * np.log(m[lookup(s + design.horizon_ms)] / m[i]),
                    )
                )
            )
    if not rows:
        raise ValueError("No complete observation windows")
    return pd.concat(rows, ignore_index=True)


def folds(times, cuts, horizon):
    """Expanding windows in the caller's units for one recording."""
    t = np.asarray(times)
    if np.any(np.diff(cuts) <= 0) or horizon <= 0:
        raise ValueError("invalid cuts")
    for start, stop in zip(cuts, cuts[1:]):
        yield (t + horizon < start), ((t >= start) & (t + horizon < stop))
