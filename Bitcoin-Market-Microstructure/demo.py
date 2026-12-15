"""Run the forecasting pipeline on a deterministic synthetic feed."""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from features import SECOND, make_features, future_returns


def simulate(n=72 * 3600, seed=17):
    rng = np.random.default_rng(seed)
    grid = np.arange(1, n + 1, dtype=np.int64) * SECOND
    shocks = rng.normal(size=n)
    mid = 90000 * np.exp(np.cumsum(shocks) / 10000)
    books, trades, events = {}, {}, {}
    for venue in ("spot", "perp"):
        price = mid if venue == "spot" else mid + rng.normal(10, 2, n)
        for kind in ("book", "trades"):
            events[venue + "_" + kind] = [(0, True)]
            frame = pd.DataFrame(dict(ts_local=grid - rng.integers(1, SECOND, n),
                                      recv_seq=np.arange(n), value_status="ok",
                                      clock_backstep=False))
            if kind == "book":
                books[venue] = [frame.assign(
                    bid_px=price - 0.5, ask_px=price + 0.5,
                    bid_qty=rng.exponential(size=n), ask_qty=rng.exponential(size=n))]
            else:
                trades[venue] = frame.assign(
                    trade_uid=np.arange(n), qty=rng.exponential(size=n),
                    price=price, is_buyer_maker=rng.random(n) < 0.5)
    return grid, books, trades, events


def split(grid, X, y, h, boundary):
    valid = np.isfinite(X).all(axis=1) & np.isfinite(y)
    return valid & (grid + h * SECOND < boundary), valid & (grid >= boundary)


def models():
    tree = HistGradientBoostingRegressor(
        loss="squared_error", learning_rate=.05, max_iter=120, max_leaf_nodes=7,
        max_depth=3, min_samples_leaf=256, max_bins=127, l2_regularization=10,
        early_stopping=False, random_state=17,
    )
    ridge = make_pipeline(StandardScaler(), Ridge(alpha=1.0, solver="cholesky"))
    return {"ridge": ridge, "trees": tree}


def partitions(grid, X, y, h):
    """Chronological 60/20/20 split with labels purged at both boundaries."""
    left, right = grid[3 * len(grid) // 5], grid[4 * len(grid) // 5]
    train, after_train = split(grid, X, y, h, left)
    development, test = split(grid, X, y, h, right)
    return train, after_train & development, test


def run():
    grid, X, _, spot, _ = make_features(*simulate())
    print("72-hour synthetic random walk | 60% train, 20% validation, 20% test")
    for h in (5, 30):
        y, _ = future_returns(grid, spot, h, spot["ts"].max(), grid[-1] + SECOND)
        train, validation, test = partitions(grid, X, y, h)
        print(f"{h}s eligible rows: {train.sum()} / {validation.sum()} / {test.sum()}")
        losses = {}
        for name, model in models().items():
            pred = model.fit(X[train], y[train]).predict(X[validation])
            losses[name] = np.sqrt(np.mean((y[validation] - pred) ** 2))
            print(f"  validation {name}: RMSE={losses[name]:.4f} bp")

        winner = min(losses, key=losses.get)
        development, _ = split(grid, X, y, h, grid[4 * len(grid) // 5])
        selected = models()[winner].fit(X[development], y[development])
        error = y[test] - selected.predict(X[test])
        r2 = 1 - error @ error / (y[test] @ y[test])
        rmse = np.sqrt(np.mean(error ** 2))
        print(f"  test {winner}: R²={r2:.5f} RMSE={rmse:.4f} bp")


if __name__ == "__main__":
    with threadpool_limits(limits=1):
        run()
