"""Ordered streaming audit and compact receipt-time features. Writes ONLY to a private cache."""

import hashlib
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from numba import njit

from integrity import OUT

VEN = {
    "kraken_spot": "K",
    "kraken_perp": "P",
    "coinbase_spot": "C",
    "kraken_perp_legacy": "L",
}
NS = 10**9
LEVELS = ["bid_prices", "bid_sizes", "ask_prices", "ask_sizes"]


@njit(cache=True)
def calculate(bp, bq, ap, aq, snap, previous):
    # Signed level-by-rank OFI, plus size additions and removals at matching prices.
    out = np.zeros((len(bp), 14))
    for i in range(len(bp)):
        b = a = o = add = rem = 0.0
        scale = 0
        for j in range(25):
            v = bp[i, j]
            w = ap[i, j]
            x = bq[i, j]
            y = aq[i, j]
            if not (0 < v < w and x > 0 and y > 0 and np.isfinite(v + w + x + y)):
                raise ValueError("bad/crossed price or size")
            if j and (bp[i, j - 1] <= v or ap[i, j - 1] >= w):
                raise ValueError("ladder")
            u, s, r, t = previous[0, j], previous[1, j], previous[2, j], previous[3, j]
            if not snap[i]:
                o += (
                    (x if v >= u else 0.0)
                    - (s if v <= u else 0.0)
                    - (y if w <= r else 0.0)
                    + (t if w >= r else 0.0)
                )
                if v == u:
                    add += max(0.0, x - s)
                    rem += max(0.0, s - x)
                if w == r:
                    add -= max(0.0, y - t)
                    rem -= max(0.0, t - y)
            previous[0, j] = v
            previous[1, j] = x
            previous[2, j] = w
            previous[3, j] = y
            b += x
            a += y
            if j == 0 or j == 4 or j == 9 or j == 24:
                out[i, scale] = (b - a) / (b + a)
                out[i, scale + 4] = o
                scale += 1
        out[i, 8] = b + a
        out[i, 9] = (bq[i, 0] + aq[i, 0]) / (b + a)
        mid = (bp[i, 0] + ap[i, 0]) / 2
        out[i, 10] = (
            1e4 * ((bp[i, 0] - bp[i, 24]) / b - (ap[i, 24] - ap[i, 0]) / a) / mid
        )
        out[i, 11] = add
        out[i, 12] = rem
        out[i, 13] = 1e4 * (ap[i, 24] - bp[i, 24]) / mid
    return out


def run(paths, cache):
    cache.mkdir(exist_ok=True, parents=True)
    inv = pd.read_csv(OUT / "inventory.csv")
    zips = [zipfile.ZipFile(f) for f in paths]
    prev = {v: np.zeros((4, 25)) for v in VEN.values()}
    seq = 0
    last = -1
    market = 0
    origin = None
    schema = None
    rows = []
    counts = []
    sysrows = []
    clocks = []
    lastwall = -1
    lastframe = 0
    for idx in range(0, len(inv), 16):
        buf = []
        for x in inv.iloc[idx : idx + 16].itertuples():
            raw = zips[x.archive - 1].read(x.path)
            if hashlib.sha256(raw).hexdigest() != x.sha256:
                raise ValueError("changed bytes")
            pf = pq.ParquetFile(pa.BufferReader(raw))
            if schema is None:
                schema = pf.schema_arrow
            assert (
                schema.equals(pf.schema_arrow, check_metadata=True)
                and schema.metadata[b"btc.capture"] == b"2.0.3"
            )
            t = pf.read(use_threads=False)
            n = len(t)
            r = t["recv_seq"].to_numpy()
            mono = t["recv_mono_ns"].to_numpy()
            wall = t["ts_local"].to_numpy()
            if origin is None:
                origin = int(mono[0])
            assert (
                np.array_equal(r, np.arange(seq + 1, seq + 1 + n))
                and mono[0] >= last
                and (np.diff(mono) >= 0).all()
            )
            assert np.all(wall // 3600000000 % 24 == x.hour)
            m = n - pc.sum(pc.equal(t["channel"], "system")).as_py()
            frame = pc.drop_null(t["frame_id"]).to_numpy()
            dif = np.diff(np.r_[lastframe, frame])
            rows.append(
                [
                    x.part,
                    n,
                    m,
                    seq + 1,
                    seq + n,
                    (mono[0] - origin) / NS,
                    (mono[-1] - origin) / NS,
                    int(wall[0]),
                    int(wall[-1]),
                    int((np.diff(np.r_[lastwall, wall]) < 0).sum()),
                    (dif < 0).sum(),
                    (dif > 1).sum(),
                    t["raw"].length() - t["raw"].null_count,
                ]
            )
            if len(frame):
                lastframe = frame[-1]
            last = int(mono[-1])
            lastwall = wall[-1]
            seq += n
            market += m
            buf.append(t)
        tab = pa.concat_tables(buf)
        chunk = idx // 16

        def save(name, d):
            d.to_parquet(
                cache / f"{name}-{chunk:04d}.parquet", index=False, compression="zstd"
            )

        system = (
            tab.filter(pc.equal(tab["channel"], "system"))
            .select(
                [
                    "recv_seq",
                    "recv_mono_ns",
                    "ts_local",
                    "event",
                    "venue",
                    "metric_us",
                    "detail",
                    "clock_status",
                    "clock_segment",
                    "clock_rtt_us",
                    "offset_us",
                    "clock_source",
                ]
            )
            .to_pandas()
        )
        system["t"] = system.recv_mono_ns - origin
        sysrows.append(system)
        base = tab.select(
            [
                "clock_status",
                "clock_segment",
                "clock_backstep",
                "offset_us",
                "clock_rtt_us",
                "ts_local",
                "ts_utc_est",
            ]
        ).to_pandas()
        assert (base.ts_local + base.offset_us - base.ts_utc_est).dropna().eq(0).all()
        clocks.append(
            base.groupby(
                [
                    "clock_status",
                    "clock_segment",
                    "clock_backstep",
                    "offset_us",
                    "clock_rtt_us",
                ],
                dropna=False,
            )
            .size()
            .reset_index(name="n")
        )
        for venue, v in VEN.items():
            em = pc.equal(tab["venue"], venue)
            for ch in ("book", "trade", "ticker"):
                mask = pc.and_(em, pc.equal(tab["channel"], ch))
                if not pc.any(mask).as_py():
                    continue
                part = tab.filter(mask)
                keys = [
                    "recv_mono_ns",
                    "ts_local",
                    "session_id",
                    "frame_id",
                    "snapshot",
                    "ts_exchange",
                    "ts_transaction",
                    "exchange_seq",
                    "clock_status",
                    "clock_segment",
                    "offset_us",
                    "checksum",
                ]
                keys += (
                    [
                        "bid_px",
                        "ask_px",
                        "bid_qty",
                        "ask_qty",
                        "price_changed",
                        "bbo_changed",
                    ]
                    if ch != "trade"
                    else [
                        "qty",
                        "price",
                        "trade_uid",
                        "taker_side",
                        "is_buyer_maker",
                        "id_status",
                        "trade_type",
                    ]
                )
                d = part.select(keys).to_pandas()
                d["t"] = d.pop("recv_mono_ns") - origin
                if ch == "book":
                    levels = []
                    for key, top in zip(
                        LEVELS, ["bid_px", "bid_qty", "ask_px", "ask_qty"]
                    ):
                        a = part[key]
                        assert (
                            pc.all(pc.equal(pc.list_value_length(a), 25)).as_py()
                            and not a.null_count
                        )
                        vals = pc.list_flatten(a).to_numpy().reshape(-1, 25)
                        assert np.array_equal(vals[:, 0], d[top])
                        levels.append(vals)
                    new = calculate(*levels, d.snapshot.to_numpy(bool), prev[v])
                    for j, key in enumerate(
                        "q1 q5 q10 q25 o1 o5 o10 o25 depth conc slope add rem width".split()
                    ):
                        d[key] = new[:, j]
                    if v == "K":
                        # Save the exact receipt used at each execution query, including the last state per chunk.
                        rt = d.t.to_numpy()
                        cuts = (
                            np.arange(rt[0] // NS, rt[-1] // NS + 2)[:, None] * NS
                            + np.array([0, 10, 25, 50, 100, 250, 500]) * 10**6
                        )
                        take = np.unique(
                            np.r_[
                                np.searchsorted(rt, cuts.ravel(), "right") - 1,
                                len(rt) - 1,
                            ]
                        )
                        take = take[take >= 0]
                        np.savez_compressed(
                            cache / f"depth-{chunk:04d}.npz",
                            t=rt[take],
                            levels=np.stack([a[take] for a in levels], axis=1),
                        )
                counts.append([chunk, v, ch, len(d)])
                save(v + ch, d)
        if idx % 320 == 0:
            print(idx, seq, market, flush=True)
    assert (
        seq == 37003204 and market == 36991809 and sum(k[-1] for k in counts) == market
    )
    out = pd.DataFrame(
        rows,
        columns="part rows market first last start_s end_s first_local_us last_local_us backsteps frame_back frame_jump raw_present".split(),
    )
    out.to_csv(OUT / "parts.csv", index=False)
    pd.concat(sysrows).to_parquet(cache / "system.parquet", index=False)
    clk = pd.concat(clocks)
    clk.groupby(list(clk.columns[:-1]), dropna=False).n.sum().reset_index().to_csv(
        OUT / "clock.csv", index=False
    )
    (cache / "complete.json").write_text(
        json.dumps(dict(origin=origin, last=last, rows=seq, market=market), indent=2)
    )
    print(out.sum(), flush=True)


if __name__ == "__main__":
    run([Path(x) for x in sys.argv[1:3]], Path(sys.argv[3]))
