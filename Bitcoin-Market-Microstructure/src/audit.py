"""Independent audit of visible states, reconnections, receipt clocks and continuity."""

import gc
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from integrity import OUT

NS = 10**9
S = "KPC"
VEN = {
    "kraken_spot": "K",
    "kraken_perp": "P",
    "coinbase_spot": "C",
    "kraken_perp_legacy": "L",
}


def frames(cache, name, cols=None):
    for f in sorted(cache.glob(name + "-*.parquet")):
        yield pd.read_parquet(f, columns=cols, use_threads=False)


def pct(v):
    if not len(v):
        return [np.nan] * 3
    return list(np.nanquantile(v, [0.05, 0.5, 0.95]))


def eventtimes(cache):
    sysd = pd.read_parquet(cache / "system.parquet")
    assert sysd.event.iloc[0] == "run_start" and sysd.event.iloc[-1] == "run_end"
    sysd["sec"] = sysd.t / NS
    sysd["local_utc"] = pd.to_datetime(sysd.ts_local, unit="us")
    sysd.groupby(["venue", "event"]).size().rename("n").reset_index().to_csv(
        OUT / "system_counts.csv", index=False
    )
    keep = ~sysd.event.isin(
        ["pulse", "clock_sample", "coinbase_sequence", "connecting", "connected"]
    )
    sysd.loc[
        keep, ["sec", "local_utc", "venue", "event", "metric_us", "detail"]
    ].to_csv(OUT / "incidents.csv", index=False)
    print(sysd.event.value_counts(), sysd.iloc[-1][["detail", "sec"]])
    return sysd


def inspect(cache, v, ch, clock, ages, counts, sessions, hourly):
    stats = dict(
        feed=v,
        channel=ch,
        rows=0,
        frames=0,
        snapshots=0,
        unique_sessions=0,
        price_changes=0,
        bbo_changes=0,
        nonpositive_or_crossed=0,
        flag_mismatch=0,
        first_without_snapshot=0,
        duplicates=0,
        sequence_breaks=0,
        id_jumps=0,
        checksum_present=0,
        negative_ages=0,
        exchange_reversals=0,
        zero_or_missing_stamp=0,
    )
    batch = []
    prev = None
    prior = None
    uid = set()
    sid = {}
    hr = []
    for d in frames(cache, v + ch):
        assert d.t.is_monotonic_increasing
        n = len(d)
        snap = d.snapshot.to_numpy(bool)
        stats["rows"] += n
        stats["snapshots"] += snap.sum()
        stats["checksum_present"] += d.checksum.notna().sum()
        for k, q in d.groupby("session_id", sort=False):
            if k not in sid:
                sid[k] = [q.t.iloc[0] / NS, q.t.iloc[-1] / NS, 0]
                if ch != "trade":
                    stats["first_without_snapshot"] += int(not q.snapshot.iloc[0])
            sid[k][1] = q.t.iloc[-1] / NS
            sid[k][2] += len(q)
        if prev is None:
            prev = d.iloc[0]

        def diff(c):
            a = d[c].to_numpy()
            return np.diff(np.r_[prev[c], a])

        newframe = diff("frame_id") != 0
        if prior is None:
            newframe[0] = True
        stats["frames"] += newframe.sum()
        ex = diff("ts_exchange")
        stats["exchange_reversals"] += int(((ex < 0) & ~snap).sum())
        if ch == "trade":
            assert (
                (d.qty > 0).all()
                and (d.price > 0).all()
                and (d.is_buyer_maker == d.taker_side.eq("sell")).all()
                and d.trade_uid.notna().all()
            )
            stats["id_jumps"] += d.id_status.eq("jump").sum()
            k = len(uid)
            uid.update(d.trade_uid)
            stats["duplicates"] += len(d) + k - len(uid)
        else:
            assert not d[["bid_px", "ask_px", "bid_qty", "ask_qty"]].isna().any().any()
            stats["nonpositive_or_crossed"] += (
                (d.bid_px <= 0)
                | (d.ask_px <= d.bid_px)
                | (d.bid_qty <= 0)
                | (d.ask_qty <= 0)
            ).sum()
            price = ((diff("bid_px") != 0) | (diff("ask_px") != 0)) & ~snap
            bbo = (price | (diff("bid_qty") != 0) | (diff("ask_qty") != 0)) & ~snap
            stats["bbo_changes"] += bbo.sum()
            stats["price_changes"] += price.sum()
            stats["flag_mismatch"] += (
                (price != d.price_changed) | (bbo != d.bbo_changed)
            ).sum()
            if ch == "book" and v == "L":
                stats["sequence_breaks"] += ((diff("exchange_seq") != 1) & ~snap).sum()
        good = d.ts_exchange.gt(0).to_numpy() & ~snap
        stats["zero_or_missing_stamp"] += (~good & ~snap).sum()
        raw = (d.ts_local - d.ts_exchange).to_numpy()
        stats["negative_ages"] += ((raw < 0) & good).sum()
        sr = np.where(good, raw, np.nan)
        eng = np.where(d.ts_transaction > 0, d.ts_local - d.ts_transaction, np.nan)
        ts = d.t.to_numpy()
        dt = diff("t") / 1e6
        if prior is None:
            dt[0] = np.nan
        session = d.session_id.ne(d.session_id.shift()).to_numpy()
        session[0] = prior != d.session_id.iloc[0]
        dt[session] = np.nan
        batch.append(
            (
                ts,
                dt.astype("float32"),
                sr.astype("float32"),
                (sr + d.offset_us.to_numpy()).astype("float32"),
                eng.astype("float32") if v == "C" else None,
            )
        )
        prev = d.iloc[-1]
        prior = prev.session_id
    if not batch:
        return
    for i, (start, stop, n) in enumerate(sid.values()):
        sessions.append([v, ch, i + 1, start, stop, n])
    stats["unique_sessions"] = len(sid)

    def gather(i):
        return np.concatenate([a[i] for a in batch])

    t = gather(0)
    r = gather(1)
    gaps = np.diff(t)
    stats.update(
        first_s=t[0] / NS,
        last_s=t[-1] / NS,
        p50_inter_ms=np.nanmedian(r),
        p95_inter_ms=np.nanquantile(r, 0.95),
        max_gap_s=gaps.max() / NS,
        gaps_gt_1s=(gaps > NS).sum(),
        excess_s_above_1=np.maximum(0, gaps - NS).sum() / NS,
        gaps_gt_5s=(gaps > 5 * NS).sum(),
        gaps_gt_30s=(gaps > 30 * NS).sum(),
        active_seconds=len(np.unique(t // NS)),
    )
    for i, key in [(2, "envelope"), (3, "adjusted_envelope"), (4, "latest_event")]:
        if i == 4 and not (v == "C" and ch == "book"):
            continue
        a = gather(i) / 1000
        if np.isnan(a).all():
            continue
        ages.append(
            [
                v,
                ch,
                key,
                np.isfinite(a).sum(),
                *pct(a),
                np.nanpercentile(a, 99),
                (a < 0).sum(),
            ]
        )
        for hr in range(10):
            l, u = np.searchsorted(t, np.array([hr, hr + 1]) * 3600 * NS)
            hourly.append([v, ch, key, hr + 1, u - l, *pct(a[l:u])])
    stats["hz"] = stats["frames"] / 36000
    counts.append(stats)
    print(v, ch, len(t), stats["flag_mismatch"], stats["sequence_breaks"], flush=True)


def audit(cache):
    s = eventtimes(cache)
    counts = []
    sessions = []
    ages = []
    hourly = []
    for v in "KCPL":
        for ch in ("trade", "ticker", "book"):
            inspect(cache, v, ch, s, ages, counts, sessions, hourly)
            gc.collect()
    for name, rows, cols in [
        ("feeds", counts, None),
        ("ages", ages, "feed channel stamp n p05_ms p50_ms p95_ms p99_ms negative"),
        ("sessions", sessions, "feed channel number start_s end_s n"),
        ("hourly_feeds", hourly, "feed channel stamp hour n p05_ms p50_ms p95_ms"),
    ]:
        pd.DataFrame(rows, columns=cols.split() if cols else None).to_csv(
            OUT / (name + ".csv"), index=False
        )
    assert sum(x["rows"] for x in counts) == 36991809
    # Heartbeats and subscription messages do not appear as market rows.
    cb = (
        pd.concat(
            [
                d
                for ch in ["book", "trade"]
                for d in frames(
                    cache, "C" + ch, ["t", "session_id", "exchange_seq", "frame_id"]
                )
            ]
        )
        .sort_values("frame_id")
        .drop_duplicates("frame_id")
    )
    cb["delta"] = cb.groupby("session_id").exchange_seq.diff()
    cb.groupby("session_id", sort=False).agg(
        first=("exchange_seq", "first"),
        last=("exchange_seq", "last"),
        frames=("t", "size"),
        reversals=("delta", lambda x: (x <= 0).sum()),
        unrepresented_numbers=("delta", lambda x: (x - 1).clip(lower=0).sum()),
    ).reset_index(drop=True).to_csv(OUT / "coinbase_frames.csv", index=False)


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
