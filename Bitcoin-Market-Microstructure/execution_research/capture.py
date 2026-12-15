"""Ingest the original Kraken recording and reconstruct the six historical features."""

from pathlib import Path
from zipfile import ZipFile
import hashlib
import json
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

US = 1_000_000
START = 1796379085337000
SPLIT = 1796586445337000
EXT = 1796628327898391  # one microsecond past the last receipt in the original export
FEEDS = {
    "spot_book": "kraken_spot.bookTicker",
    "perp_book": "kraken_perp.bookTicker",
    "spot_trades": "kraken_spot.aggTrade",
    "perp_trades": "kraken_perp.aggTrade",
}
COMMON = [
    "ts_local",
    "ts_exchange",
    "recv_seq",
    "clock_backstep",
    "value_status",
    "session_id",
]
BOOK = ["bid_px", "ask_px", "bid_qty", "ask_qty"]
TRADE = ["trade_uid", "price", "qty", "is_buyer_maker"]


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def ingest(path, cache):
    """Stream ZIP members without unpacking filesystem paths. Cache by source hash."""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    manifest = cache / "ingest.json"
    sha = digest(path)
    if manifest.exists():
        old = json.loads(manifest.read_text())
        if old["sha256"] == sha and all(
            (cache / (k + ".parquet")).exists()
            and digest(cache / (k + ".parquet")) == old["hashes"][k]
            for k in FEEDS
        ):
            return old
    info = dict(sha256=sha, hashes={}, events={}, counts={}, parts={})
    with ZipFile(path) as z:
        logs = [n for n in z.namelist() if n.endswith(".jsonl") and "logs/" in n]
        if len(logs) != 1:
            raise ValueError("Expected one recording log.")
        log = [json.loads(b) for b in z.read(logs[0]).splitlines()]
        if log[-1]["event"] != "run_end" or log[-1]["status"] != "ok":
            raise ValueError("Incomplete recording")
        info["end_us"] = log[-1]["capture_end_us"]
        for feed, key in FEEDS.items():
            venue, kind = key.split(".")
            events = sorted(
                (r["ts"], int(r["event"] == "connected"))
                for r in log
                if r.get("feed") == key and r["event"] in ["connected", "retry"]
            )
            info["events"][feed] = events
            names = sorted(
                n
                for n in z.namelist()
                if n.endswith(".parquet") and f"/{kind}/venue={venue}/" in "/" + n
            )
            cols = COMMON + (BOOK if feed.endswith("book") else TRADE)
            dest = cache / (feed + ".parquet")
            count = 0
            pending = []
            writer = None
            try:
                for i, name in enumerate(names):
                    part = pq.ParquetFile(pa.BufferReader(z.read(name))).read(
                        columns=cols, use_threads=False
                    )
                    pending.append(part)
                    if len(pending) >= 160 or i == len(names) - 1:
                        block = pa.concat_tables(pending).combine_chunks()
                        if writer is None:
                            writer = pq.ParquetWriter(
                                dest, block.schema, compression="zstd"
                            )
                        writer.write_table(block)
                        count += len(block)
                        pending = []
            finally:
                if writer:
                    writer.close()
            if count != log[-1]["feeds"][key]["rows"]:
                raise ValueError("Recorder count mismatch for " + key)
            info["counts"][feed] = count
            info["parts"][feed] = len(names)
            info["hashes"][feed] = digest(dest)
            print(feed, count, "rows", len(names), "parts", flush=True)
        if sum(info["counts"].values()) != log[-1]["sealed"]:
            raise ValueError("Incomplete ZIP")
    manifest.write_text(json.dumps(info, indent=2))
    return info


TREE = dict(
    loss="squared_error",
    learning_rate=0.05,
    max_iter=120,
    max_leaf_nodes=7,
    max_depth=3,
    min_samples_leaf=256,
    max_bins=127,
    l2_regularization=10,
    early_stopping=False,
    random_state=17,
)


class Stream:
    def __init__(self, path, events, book):
        self.events = np.array(events, dtype=np.int64)
        d = pq.read_table(path, use_threads=False).to_pandas(split_blocks=True)
        if (
            d.clock_backstep.any()
            or not d.value_status.eq("ok").all()
            or d.isna().any().any()
        ):
            raise ValueError("Check missing values or invalid rows.")
        t = d.ts_local.to_numpy()
        if np.any(np.diff(t) < 0) or np.any(
            (np.diff(t) == 0) & (np.diff(d.recv_seq) <= 0)
        ):
            raise ValueError("Unexpected order in capture.")
        self.t = t
        self.ahead = d.ts_exchange.to_numpy() > t
        if book:
            if (d.bid_px >= d.ask_px).any() or (d[BOOK] <= 0).any().any():
                raise ValueError("Invalid BBO")
            self.bid = d.bid_px.to_numpy()
            self.ask = d.ask_px.to_numpy()
            self.bq = d.bid_qty.to_numpy()
            self.aq = d.ask_qty.to_numpy()
            self.mid = (self.bid + self.ask) * 0.5
        else:
            if (
                d.trade_uid.duplicated().any()
                or (d.qty <= 0).any()
                or (d.price <= 0).any()
            ):
                raise ValueError("Duplicate or invalid trades")
            self.price = d.price.to_numpy()
            self.qty = d.qty.to_numpy()
            self.sign = np.where(d.is_buyer_maker, -1.0, 1.0)

    def at(self, t, fresh=5 * US):
        """Latest receipt known at query, plus live connection number. Zero is invalid."""
        j = np.searchsorted(self.t, t, "right") - 1
        k = np.searchsorted(self.events[:, 0], t, "right") - 1
        i = np.maximum(0, j)
        start, up = np.moveaxis(self.events[np.maximum(k, 0)], -1, 0)
        good = (
            (k >= 0)
            & (up == 1)
            & (j >= 0)
            & (self.t[i] >= start)
            & (t - self.t[i] <= fresh)
            & (t <= self.t[-1])
        )
        return i, np.where(good, k + 1, 0)

    def book_features(self, grid):
        i, e = self.at(grid)
        m = np.where(e > 0, self.mid[i], np.nan)
        s = 10000 * (self.ask[i] - self.bid[i]) / m
        imb = (self.bq[i] - self.aq[i]) / (self.bq[i] + self.aq[i])
        return m, s, imb, e

    def flow(self, grid):
        i, e = self.at(grid, 30 * US)
        bins = (self.t + US - 1) // US - grid[0] // US
        valid = (bins >= 0) & (bins < len(grid))

        def volume(w):
            per = np.bincount(bins[valid], weights=w[valid], minlength=len(grid))
            return np.convolve(per, np.ones(5))[: len(grid)]

        gross = volume(self.qty)
        net = volume(self.sign * self.qty)
        flow = np.divide(net, gross, out=np.zeros_like(net), where=gross > 0)
        complete = np.zeros(len(grid), bool)
        complete[5:] = (e[5:] == e[:-5]) & (
            np.convolve((e > 0).astype(int), np.ones(6), mode="valid") == 6
        )
        return np.where(complete, flow, np.nan)


def labels(grid, mid, epoch):
    y = np.full(len(grid), np.nan)
    valid = (epoch[5:] == epoch[:-5]) & (
        np.convolve(np.isfinite(mid).astype(int), np.ones(6), mode="valid") == 6
    )
    i = np.flatnonzero(valid)
    y[i] = 1e4 * np.log(mid[i + 5] / mid[i])
    return y


def build(cache, info, out):
    from sklearn.ensemble import HistGradientBoostingRegressor
    from threadpoolctl import threadpool_limits

    grid = np.arange((START + US - 1) // US, info["end_us"] // US + 1) * US
    features = {}
    counts = []
    saved = {}
    for feed in FEEDS:
        s = Stream(
            cache / (feed + ".parquet"), info["events"][feed], feed.endswith("book")
        )
        if feed.startswith("spot"):
            saved[feed] = s
        for tag, a, b in [
            ("development", START, SPLIT),
            ("original", SPLIT, EXT),
            ("extension", EXT, info["end_us"] + 1),
        ]:
            l, r = np.searchsorted(s.t, [a, b])
            counts.append(
                dict(
                    period=tag,
                    feed=feed,
                    messages=r - l,
                    exchange_ahead_share=s.ahead[l:r].mean(),
                    max_internal_gap_s=np.diff(s.t[l:r]).max() / US,
                    retries=sum(a <= t < b and not u for t, u in info["events"][feed]),
                )
            )
        features[feed] = (
            s.book_features(grid) if feed.endswith("book") else s.flow(grid)
        )
        del s
    pd.DataFrame(counts).to_csv(out / "capture.csv", index=False)
    m, s, imb, e = features["spot_book"]
    p, _, pimb, _ = features["perp_book"]
    X = np.column_stack(
        [
            imb,
            s,
            pimb,
            1e4 * np.log(p / m),
            features["spot_trades"],
            features["perp_trades"],
        ]
    )
    y = labels(grid, m, e)
    ready = np.isfinite(X).all(axis=1)
    train = ready & np.isfinite(y) & (grid + 5 * US < SPLIT)
    if train.sum() != 206810:
        raise ValueError(f"Unexpected training count {train.sum()}")
    with threadpool_limits(limits=1):
        model = HistGradientBoostingRegressor(**TREE).fit(X[train], y[train])
        use = ready & (grid >= SPLIT)
        predictions = model.predict(X[use])
    df = pd.DataFrame(
        dict(
            t_us=grid[use],
            prediction=predictions,
            actual=y[use],
            mid=m[use],
            spread=s[use],
        )
    )
    df.to_parquet(cache / "signals.parquet", index=False)
    print(
        "Model fit",
        train.sum(),
        "origins. Feature-ready decisions",
        len(df),
        flush=True,
    )
    return df, saved["spot_book"], saved["spot_trades"]
