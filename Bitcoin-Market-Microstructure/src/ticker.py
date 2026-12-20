"""Ingest the original Kraken recording and reconstruct the six historical features."""

import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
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


from scipy.stats import spearmanr

ROOT = Path(__file__).resolve().parent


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


def axes(b, p, sf, pf, g):
    m, spread, imb, _ = b.book_features(g)
    pm, _, pi, _ = p.book_features(g)
    return np.column_stack(
        [imb, spread, pi, 1e4 * np.log(pm / m), sf.flow(g), pf.flow(g)]
    )


def load(path, cache):
    info = ingest(path, cache)
    if (
        info["sha256"]
        != "ee9c92a2665fea1ef323590a1b0a7ae1c565b10a511dbc9a0a60503fb903a3af"
    ):
        raise ValueError("This replication needs the unchanged 74-hour ZIP.")

    def stream(k):
        return Stream(cache / (k + ".parquet"), info["events"][k], k.endswith("book"))

    b, p = stream("spot_book"), stream("perp_book")
    x = axes(b, p, stream("spot_trades"), stream("perp_trades"), grid(info["end_us"]))
    return grid(info["end_us"]), x, b, info["end_us"]


def grid(end):
    return np.arange((START + US - 1) // US, end // US + 1) * US


def outcome(b, g, h_ms, delay=0):
    """Valid path uses every intervening whole-second offset and the exact endpoint."""
    start = g + delay * 1000
    end = start + h_ms * 1000
    i, ei = b.at(start)
    j, ej = b.at(end)
    valid = (ei > 0) & (ei == ej)
    if h_ms >= 1000:
        length = h_ms // 1000 + 1
        continuous = np.zeros(len(g), bool)
        if len(g) >= length:
            continuous[: len(g) - length + 1] = (
                np.convolve((ei > 0).astype(int), np.ones(length, dtype=int), "valid")
                == length
            )
        valid &= continuous
    return np.where(valid, 1e4 * np.log(b.mid[j] / b.mid[i]), np.nan), i, j


def metric(y, p):
    return dict(
        n=len(y),
        ic=np.corrcoef(p, y)[0, 1],
        rank_ic=spearmanr(p, y).statistic,
        r2=1 - np.sum((p - y) ** 2) / np.sum(y * y),
        rmse=np.mean((p - y) ** 2) ** 0.5,
    )


def verify_legacy(d):
    ref = json.loads((ROOT / "forecast_digest.json").read_text())
    idx = np.concatenate(
        [
            np.arange(start, stop + 1, US, dtype="<i8")
            for start, stop in ref["ranges_inclusive_us"]
        ]
    )
    p = d.set_index("t_us").loc[idx, "prediction"].to_numpy(dtype="<f8")
    sha = hashlib.sha256(idx.tobytes() + p.tobytes()).hexdigest()
    if sha != ref["forecast_digest"]:
        raise ValueError("Rebuilt predictions differ from the historical reference.")
    return len(idx)
