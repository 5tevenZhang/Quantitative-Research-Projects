"""Small-order economic accounting. All sides use buy +1, sell -1."""

import numpy as np

BPS = 1e4
Q = 0.001
FEE = 5.0
STRESS = 2.0


def touch(book, i, side):
    return np.where(side > 0, book.ask[i], book.bid[i]), np.where(
        side > 0, book.aq[i], book.bq[i]
    )


def sweep(px, shown, side, size, penalty=STRESS):
    """Price displayed units at the touch and stress only excess units."""
    residual = np.clip(1 - shown / size, 0, 1)
    return px * (1 + side * residual * penalty / BPS)


def shortfall(price, arrival, side, fee):
    """USD fee proportional to executed value. Positive means worse."""
    return (side * (price - arrival) + price * (fee / BPS)) / arrival * BPS


def round_trip(entry, exit, side, qty, fee):
    return qty * (side * (exit - entry) - (entry + exit) * fee / BPS)


def drawdown(path):
    equity = np.r_[0.0, np.cumsum(path)]
    return np.max(np.maximum.accumulate(equity) - equity)
