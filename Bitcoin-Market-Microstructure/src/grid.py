"""Backward joins on the monotonic nanosecond clock. All offsets are real receipt cutoffs."""

import gc
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from audit import NS, VEN, frames

MS = 10**6
DELAY = [0, 62, 63, 92, 131, 155, 193, 250, 500]
SHIFT = [0, 10, 25, 50, 100, 250, 500, 1000, 2000]
PHASES = np.array(
    sorted({0, 10, 25, 50, 100, 250, 500, 750, 900, 950} | {(-d) % 1000 for d in DELAY})
)
T = np.arange(36000, dtype="int64") * NS


def clear(spans, a, b):
    if len(spans) == 0:
        return np.ones(np.broadcast(a, b).shape, dtype=bool)
    x = np.asarray(sorted(map(tuple, spans)), dtype="int64")
    ends = np.r_[-(10**17), np.maximum.accumulate(x[:, 1])]
    return ends[np.searchsorted(x[:, 0], b, "right")] < a


def asof(t, query):
    return np.searchsorted(t, query, side="right") - 1


def spans_of(t, limit):
    i = np.where(np.diff(t) > limit)[0]
    return list(zip(t[i] + limit, t[i + 1]))


def sysinfo(cache):
    s = pd.read_parquet(cache / "system.parquet")
    bad = []
    for r in s.itertuples():
        if r.event == "loop_lag":
            bad.append((r.t - int(abs(r.metric_us)) * 1000 - 250 * MS, r.t + 250 * MS))
        if r.event == "clock_step":
            bad.append((r.t, r.t))
    return s, bad


def prepare(cache):
    assert (cache / "complete.json").exists()
    s, bad = sysinfo(cache)
    seconds = np.arange(36005)
    cuts = (seconds[:, None] * NS + PHASES * MS).ravel()
    for feed in ["K", "C", "P", "L", "Kt", "Pt", "Lt"]:
        dest = cache / (feed + "_grid.npz")
        if dest.exists():
            continue
        book = len(feed) == 1
        name = feed[0] + ("book" if book else "ticker")
        top = ["bid_px", "ask_px", "bid_qty", "ask_qty"]
        flow = "o1 o5 o10 o25 add rem".split()
        add = "q5 q10 q25 depth conc slope width".split()
        cols = (
            ["t", "snapshot", "bbo_changed", "price_changed", "clock_status"]
            + top
            + (add + flow if book else [])
        )
        # Keep one homogeneous stream at a time and small numeric dtypes for counts.
        arr = {k: [] for k in cols}
        for d in frames(cache, name, cols):
            d.clock_status = d.clock_status.isin(["ok", "high_rtt", "kraken_only"])
            for k in cols:
                arr[k].append(
                    d[k].to_numpy(
                        copy=True,
                        dtype=(
                            bool
                            if k
                            in [
                                "clock_status",
                                "snapshot",
                                "bbo_changed",
                                "price_changed",
                            ]
                            else (
                                "int64"
                                if k == "t"
                                else ("float32" if k in flow + add else "float64")
                            )
                        ),
                    )
                )

        def get(k):
            return np.concatenate(arr.pop(k))

        t = get("t")
        snap = get("snapshot")
        i = asof(t, cuts)
        valid = i >= 0
        j = np.maximum(i, 0)
        resets = t[snap]
        snapshots = list(zip(resets, resets))
        offline = []
        for row in s[
            s.venue.map(VEN).eq(feed[0])
            & s.event.isin(
                [
                    "disconnect",
                    "sequence_gap",
                    "checksum_failure",
                    "stale_book",
                    "socket_timeout",
                    "invalid_data",
                    "retry",
                ]
            )
        ].itertuples():
            k = resets.searchsorted(row.t, "right")
            offline.append((row.t, resets[k] if k < len(resets) else 36005 * NS))
        result = dict(
            t=t[j],
            snap=snap[j],
            i=i,
            ok=valid & get("clock_status")[j],
            breaks=np.array(snapshots + offline, dtype="int64").reshape(-1, 2),
            quiet=np.array(spans_of(t, NS), dtype="int64").reshape(-1, 2),
            stale=np.array(spans_of(t, 5 * NS), dtype="int64").reshape(-1, 2),
            last=t[-1],
        )
        for k in top + (add if book else []):
            result[k] = get(k)[j]
        for k in ["bbo_changed", "price_changed"] + (flow if book else []):
            z = get(k)
            if k == "bbo_changed":
                bt = t[z]
                idx = asof(bt, cuts)
                result["bbo_age"] = np.where(
                    idx >= 0, (cuts - bt[np.maximum(idx, 0)]) / MS, 1e6
                )
            cum = np.cumsum(z, dtype="float64")
            result[k] = np.where(valid, cum[j], 0.0)
            del z, cum
        tr = pd.concat(
            list(
                frames(
                    cache,
                    feed[0] + "trade",
                    ["t", "qty", "is_buyer_maker", "price", "trade_uid"],
                )
            ),
            ignore_index=True,
        ).drop_duplicates("trade_uid")
        ts = tr.t.to_numpy()
        for secs in [1, 5]:
            r = np.searchsorted(ts, cuts, "right")
            l = np.searchsorted(ts, cuts - secs * NS, "right")
            result[f"count{secs}"] = r - l
            for key, z in [
                ("volume", tr.qty.to_numpy()),
                ("signed", tr.qty.to_numpy() * np.where(tr.is_buyer_maker, -1, 1)),
            ]:
                cum = np.r_[0.0, np.cumsum(z)]
                result[key + str(secs)] = cum[r] - cum[l]
        result["trade_stamp"] = np.where(r > 0, ts[r - 1], -(10**17))
        result["trade_gaps"] = np.array(
            spans_of(ts, 30 * NS) + [(0, ts[0]), (ts[-1], 36005 * NS)], dtype="int64"
        ).reshape(-1, 2)
        if book:
            tr.drop(columns="trade_uid").to_parquet(
                cache / (feed + "prints.parquet"), index=False
            )
        temp = dest.with_suffix(".tmp.npz")
        np.savez(temp, **result)
        temp.replace(dest)
        print(feed, len(t), len(resets), len(result["quiet"]), len(tr), flush=True)
        del t, snap, result, tr, bt
        gc.collect()


class Grid:
    def __init__(self, cache, feed):
        self.feed = feed
        p = np.load(cache / (feed + "_grid.npz"))
        self.data = {k: p[k] for k in p.files}
        self.breaks = self.data["breaks"].tolist()
        self.quiet = self.data["quiet"].tolist()
        self.stale = self.data["stale"].tolist()
        self.trade_gaps = self.data["trade_gaps"].tolist()
        self.idx = {int(x): j for j, x in enumerate(PHASES)}

    def at(self, d=0):
        sec, phase = divmod(d, 1000)
        ii = np.arange(len(T)) + sec
        ix = np.clip(ii, 0, 36004) * len(PHASES) + self.idx[phase]

        def get(k):
            return self.data[k][ix]

        q = T + d * MS
        t = get("t")
        mid = (get("ask_px") + get("bid_px")) * 0.5
        b, a = get("bid_qty"), get("ask_qty")
        return dict(
            mid=mid,
            sp=1e4 * (get("ask_px") - get("bid_px")) / mid,
            q=(b - a) / (b + a),
            sz=b + a,
            age=(q - t) / MS,
            ix=ix,
            ts=t,
            good=(ii >= 0)
            & (ii <= 36004)
            & get("ok")
            & ~get("snap")
            & (q <= self.data["last"])
            & (q >= t),
        )

    def field(self, key, d=0):
        sec, phase = divmod(d, 1000)
        return self.data[key][
            np.clip(np.arange(len(T)) + sec, 0, 36004) * len(PHASES) + self.idx[phase]
        ]

    def ret(self, h, entry=0):
        a = self.at(entry)
        b = self.at(entry + h)
        return 1e4 * np.log(b["mid"] / a["mid"])


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
