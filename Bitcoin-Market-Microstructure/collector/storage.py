"""Seal immutable Zstandard Parquet parts away from the socket event loop."""

import asyncio
import json
import os
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .feeds import GAP_US, QUOTE


META_KEY = b"btc.capture.v1"
HOUR_US = 3_600_000_000


@contextmanager
def capture_lock(root):
    """An OS-held lock is released automatically even after an unclean exit."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".capture.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(f"cannot lock {root} for writing: {exc}") from exc
        yield


def atomic_write(path, write):
    temp = path.with_name("." + path.name + ".partial")
    try:
        with temp.open("xb") as handle:
            write(handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def part_health(rows):
    """Summarise committed records so the report needn't read market prices."""
    spans = []
    flags = Counter()
    missing_ids = 0
    for row in rows:
        session, t = row["session_id"], row["ts_local"]
        if spans and spans[-1][0] == session and 0 <= t - spans[-1][2] <= GAP_US:
            spans[-1][2] = t
        else:
            spans.append([session, t, t])
        if row["value_status"] != "ok":
            flags[row["value_status"]] += 1
        if row["id_status"] not in ("first", "ok", "unavailable"):
            flags[row["id_status"]] += 1
        if row["clock_backstep"]:
            flags["clock_backstep"] += 1
        event_us = row["ts_exchange"]
        if event_us is None:
            flags["no_exchange_time"] += 1
        elif event_us > t:
            flags["exchange_ahead_of_local"] += 1
        missing_ids += row["skipped_ids_before"]
    return {"spans": spans, "flags": dict(flags), "skipped_agg_ids": missing_ids}


class ParquetStore:
    def __init__(self, root):
        import pyarrow as pa
        import pyarrow.parquet as pq
        self.root = Path(root)
        self.pa = pa
        self.pq = pq
        def required(name, dtype):
            return pa.field(name, dtype, nullable=False)
        common = [
            required("ts_local", pa.int64()), pa.field("ts_exchange", pa.int64()),
            pa.field("ts_transaction", pa.int64()), required("session_id", pa.string()),
            required("recv_seq", pa.int64()), required("id_status", pa.string()),
            required("skipped_ids_before", pa.int64()), required("clock_backstep", pa.bool_()),
            required("value_status", pa.string()),
        ]
        quote = [pa.field("update_id", pa.int64())] + [
            required(k, pa.float64()) for k in ("bid_px", "bid_qty", "ask_px", "ask_qty")
        ]
        trade = [required("agg_id", pa.int64()), pa.field("first_trade_id", pa.int64()),
                 required("last_trade_id", pa.int64()), pa.field("match_count", pa.int64()),
                 pa.field("trade_source", pa.string()), pa.field("trade_uid", pa.string())]
        trade += [required("price", pa.float64()), required("qty", pa.float64()),
                  required("is_buyer_maker", pa.bool_())]
        self.schemas = {QUOTE: pa.schema(common + quote), "aggTrade": pa.schema(common + trade)}

    def commit(self, batch):
        for feed, records in batch.items():
            hours = defaultdict(list)
            for row in records:
                hours[row["ts_local"] // HOUR_US].append(row)
            for hour, rows in hours.items():
                dt = datetime.fromtimestamp(hour * 3600, timezone.utc)
                directory = (self.root / feed.stream / f"venue={feed.venue}" / f"symbol={feed.partition_symbol}"
                             / f"date={dt:%Y-%m-%d}" / f"hour={dt:%H}")
                directory.mkdir(parents=True, exist_ok=True)
                path = directory / f"part-{rows[0]['ts_local']:019d}-{uuid4().hex}.parquet"
                table = self.pa.Table.from_pylist(rows, schema=self.schemas[feed.stream])
                health = json.dumps(part_health(rows), separators=(",", ":")).encode()
                table = table.replace_schema_metadata({META_KEY: health})
                atomic_write(path, lambda handle: self.pq.write_table(
                    table, handle, compression="zstd",
                    use_dictionary=["session_id", "id_status", "value_status"],
                ))


class BatchWriter:
    """Socket tasks append without awaiting disk. One background worker seals batches."""

    def __init__(self, commit, flush_seconds=60, batch_rows=65_536, max_pending=262_144):
        self.commit = commit
        self.flush_seconds = flush_seconds
        self.batch_rows = batch_rows
        self.max_pending = max_pending
        self.pending = defaultdict(list)
        self.count = 0
        self.sealed = 0
        self.wake = asyncio.Event()
        self.closing = False

    def append(self, feed, row):
        if self.count >= self.max_pending:
            raise RuntimeError("disk writer fell behind; pending-row limit reached")
        self.pending[feed].append(row)
        self.count += 1
        if self.count >= self.batch_rows:
            self.wake.set()

    def finish(self):
        self.closing = True
        self.wake.set()

    async def run(self):
        while True:
            if not self.closing and self.count < self.batch_rows:
                try:
                    await asyncio.wait_for(self.wake.wait(), self.flush_seconds)
                except TimeoutError:
                    pass
            self.wake.clear()
            if self.count:
                batch, size = self.pending, self.count
                self.pending, self.count = defaultdict(list), 0
                await asyncio.to_thread(self.commit, batch)
                self.sealed += size
            if self.closing and not self.count:
                return
