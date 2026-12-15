"""Receive-time features and forward spot-mid returns on an absolute UTC second grid."""
from __future__ import annotations

import numpy as np

SECOND = 1_000_000

FLOW_SECONDS = 5
QUOTE_FRESH_SECONDS = 5
TRADE_FRESH_SECONDS = 30
FEATURES = [
    "spot_queue_imbalance", "spot_spread_bp", "perp_queue_imbalance",
    "perp_spot_basis_bp", "spot_signed_volume_imbalance_5s", "perp_signed_volume_imbalance_5s",
]


def connection_state(grid, events):
    changes = np.asarray([ts for ts, _ in events], dtype="int64")
    opened = np.asarray([up for _, up in events], dtype=bool)
    ix = np.searchsorted(changes, grid, side="right") - 1
    safe = np.maximum(ix, 0)
    # A positive epoch uniquely identifies a particular connection.
    epoch = np.where((ix >= 0) & opened[safe], ix + 1, 0)
    return epoch, changes[safe]


def book_asof(batches, grid, events):
    n = len(grid)
    receive = np.full(n, -1, dtype="int64")
    sequence = np.full(n, -1, dtype="int64")
    mid = np.full(n, np.nan)
    spread = np.full(n, np.nan)
    imbalance = np.full(n, np.nan)
    # One candidate per grid second per batch. Merge by (receive time, receive sequence)
    # to handle ties, late-written parts and batches that straddle a second.
    for batch in batches:
        frame = batch.sort_values(["ts_local", "recv_seq"], kind="stable")
        frame["slot"] = (frame.ts_local + SECOND - 1) // SECOND - grid[0] // SECOND
        frame = frame.loc[frame.slot.between(0, n - 1)].drop_duplicates("slot", keep="last")
        slot = frame.slot.to_numpy()
        ts = frame.ts_local.to_numpy()
        seq = frame.recv_seq.to_numpy()
        take = (ts > receive[slot]) | ((ts == receive[slot]) & (seq > sequence[slot]))
        frame = frame.iloc[np.flatnonzero(take)]
        slot = slot[take]
        receive[slot] = ts[take]
        sequence[slot] = seq[take]
        bid, ask, qb, qa = (frame[k].to_numpy() for k in ("bid_px", "ask_px", "bid_qty", "ask_qty"))
        clean = frame.value_status.eq("ok").to_numpy() & frame.clock_backstep.eq(False).to_numpy()
        price_ok = clean & np.isfinite(bid) & np.isfinite(ask) & (bid > 0) & (ask > bid)
        size_ok = price_ok & np.isfinite(qb) & np.isfinite(qa) & (qb > 0) & (qa > 0)
        m = np.where(price_ok, (bid + ask) / 2, np.nan)
        mid[slot] = m
        spread[slot] = np.where(price_ok, 10_000 * (ask - bid) / m, np.nan)
        imbalance[slot] = np.divide(qb - qa, qb + qa, out=np.full(len(qb), np.nan), where=size_ok)

    # Fill from the most recent received update only, including invalid updates.
    last_slot = np.maximum.accumulate(np.where(receive >= 0, np.arange(n), -1))
    last = np.maximum(last_slot, 0)
    ts = receive[last]
    epoch, opened = connection_state(grid, events)
    usable = (last_slot >= 0) & (epoch > 0) & (ts >= opened) & (grid - ts <= QUOTE_FRESH_SECONDS * SECOND)
    assert np.all(ts[usable] <= grid[usable])
    return {
        "ts": ts, "epoch": epoch, "mid": np.where(usable, mid[last], np.nan),
        "spread": np.where(usable, spread[last], np.nan),
        "imbalance": np.where(usable, imbalance[last], np.nan),
    }


def all_true_windows(mask, length):
    """Result at index i describes mask[i-length+1:i+1]."""
    result = np.zeros(len(mask), dtype=bool)
    missed = np.r_[0, np.cumsum(~mask, dtype="int64")]
    if len(mask) >= length:
        result[length - 1:] = (missed[length:] - missed[:-length]) == 0
    return result


def trade_flow(frame, grid, events):
    frame = frame.sort_values(["ts_local", "recv_seq"], kind="stable")
    times = frame.ts_local.to_numpy()
    if not len(times):
        return np.full(len(grid), np.nan), np.full(len(grid), -1), {"usable_flow_grid_points": 0}
    last = np.searchsorted(times, grid, side="right") - 1
    ts = np.where(last >= 0, times[np.maximum(last, 0)], -1)
    epoch, opened = connection_state(grid, events)
    recent = (last >= 0) & (epoch > 0) & (ts >= opened) & (grid - ts <= TRADE_FRESH_SECONDS * SECOND)
    assert np.all(ts[recent] <= grid[recent])

    clean = (frame.value_status.eq("ok") & frame.clock_backstep.eq(False)
             & frame.qty.gt(0) & np.isfinite(frame.qty) & frame.price.gt(0) & np.isfinite(frame.price)
             & frame.is_buyer_maker.notna())
    excluded_values = int((~clean).sum())
    usable = frame.loc[clean].copy()
    # An exchange trade UID is stable across reconnects. Fall back to the aggregate ID if needed.
    identity = usable.trade_uid.astype("string")
    missing = identity.isna() | identity.eq("")
    if missing.any():
        fallback = usable.loc[missing, "agg_id"].astype("Int64").astype("string")
        identity.loc[missing] = "agg:" + fallback
    no_id = identity.isna()
    duplicate = identity.duplicated() & ~no_id
    usable = usable.loc[~no_id & ~duplicate]
    slot = ((usable.ts_local.to_numpy() + SECOND - 1) // SECOND - grid[0] // SECOND).astype("int64")
    inside = (slot >= 0) & (slot < len(grid))
    qty = usable.qty.to_numpy()[inside]
    side = usable.is_buyer_maker.to_numpy(dtype=bool)[inside]
    volume = np.bincount(slot[inside], weights=qty, minlength=len(grid))
    signed = np.bincount(slot[inside], weights=np.where(side, -qty, qty), minlength=len(grid))
    kernel = np.ones(FLOW_SECONDS)
    volume = np.convolve(volume, kernel, mode="full")[:len(grid)]
    signed = np.convolve(signed, kernel, mode="full")[:len(grid)]
    flow = np.divide(signed, volume, out=np.zeros(len(grid)), where=volume > 0)

    # Require a live, uninterrupted feed from t-window through t. Empty live windows have zero flow.
    uninterrupted = all_true_windows(recent, FLOW_SECONDS + 1)
    uninterrupted[FLOW_SECONDS:] &= epoch[FLOW_SECONDS:] == epoch[:-FLOW_SECONDS]
    flow[~uninterrupted] = np.nan
    return flow, ts, {
        "invalid_trade_rows": excluded_values, "duplicate_trade_rows": int(duplicate.sum()),
        "unidentified_trade_rows": int(no_id.sum()), "usable_flow_grid_points": int(uninterrupted.sum()),
    }


def make_features(grid, books, trades, events):
    """Use consecutive UTC seconds (microseconds) and sorted connection events."""
    spot = book_asof(books["spot"], grid, events["spot_book"])
    perp = book_asof(books["perp"], grid, events["perp_book"])
    spot_flow, spot_ts, spot_stats = trade_flow(trades["spot"], grid, events["spot_trades"])
    perp_flow, perp_ts, perp_stats = trade_flow(trades["perp"], grid, events["perp_trades"])
    X = np.column_stack((spot["imbalance"], spot["spread"], perp["imbalance"],
                         10_000 * np.log(perp["mid"] / spot["mid"]), spot_flow, perp_flow))
    last_input = np.maximum.reduce((spot["ts"], perp["ts"], spot_ts, perp_ts))
    available = np.isfinite(X).all(axis=1)
    assert np.all(last_input[available] <= grid[available])
    coverage = {
        "possible_grid_points": len(grid), "feature_complete_grid_points": int(available.sum()),
        "valid_spot_mid_grid_points": int(np.isfinite(spot["mid"]).sum()),
        "valid_perp_mid_grid_points": int(np.isfinite(perp["mid"]).sum()),
        "spot_trade_quality": spot_stats, "perp_trade_quality": perp_stats,
    }
    return grid, X, last_input, spot, coverage


def future_returns(grid, spot, h, last_spot_observation_us, cutoff_us):
    if not 0 < h < len(grid):
        raise ValueError("Horizon must be positive and shorter than the grid")
    mid = spot["mid"]
    n = len(grid) - h
    # Label eligibility can inspect the future spot path. Feature construction above cannot.
    no_gap = all_true_windows(np.isfinite(mid), h + 1)[h:]
    use = (no_gap & (spot["epoch"][:-h] == spot["epoch"][h:])
           & (grid[h:] <= last_spot_observation_us) & (grid[h:] < cutoff_us))
    y = np.full(len(grid), np.nan)
    starts = np.flatnonzero(use)
    y[starts] = 10_000 * np.log(mid[starts + h] / mid[starts])
    target_receive = np.full(len(grid), -1, dtype="int64")
    target_receive[:n] = spot["ts"][h:]
    assert np.all(target_receive[starts] <= grid[starts] + h * SECOND)
    return y, target_receive
