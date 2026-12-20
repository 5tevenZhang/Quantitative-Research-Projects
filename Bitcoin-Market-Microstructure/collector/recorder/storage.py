"""Atomic, immutable Parquet parts, ordered manifests and deterministic daily reports."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

from . import VERSION
from .feeds import markets
from .quality import DAY, Day, utc
from .report import render

I, B, S, F = pa.int64(), pa.bool_(), pa.string(), pa.float64()
LEVELS = pa.list_(F)
SCHEMA = pa.schema(
    [
        ("recv_seq", I),
        ("ts_local", I),
        ("recv_mono_ns", I),
        ("ts_utc_est", I),
        ("clock_segment", I),
        ("clock_backstep", B),
        ("clock_status", S),
        ("clock_source", S),
        ("offset_us", I),
        ("clock_rtt_us", I),
        ("clock_age_ms", I),
        ("venue", S),
        ("symbol", S),
        ("channel", S),
        ("session_id", S),
        ("frame_id", I),
        ("snapshot", B),
        ("ts_exchange", I),
        ("ts_transaction", I),
        ("exchange_seq", I),
        ("id_status", S),
        ("checksum", I),
        ("bid_px", F),
        ("bid_qty", F),
        ("ask_px", F),
        ("ask_qty", F),
        ("price_changed", B),
        ("bbo_changed", B),
        ("bid_prices", LEVELS),
        ("bid_sizes", LEVELS),
        ("ask_prices", LEVELS),
        ("ask_sizes", LEVELS),
        ("trade_uid", S),
        ("price", F),
        ("qty", F),
        ("is_buyer_maker", B),
        ("taker_side", S),
        ("trade_type", S),
        ("event", S),
        ("detail", S),
        ("metric_us", I),
        ("raw", S),
    ],
    metadata={b"btc.capture": VERSION.encode(), b"epoch_unit": b"microseconds"},
)


def atomic(path, write):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".partial")
    with tmp.open("wb") as f:
        write(f)
        f.flush()
        os.fsync(f.fileno())
    # An open preview in Windows can briefly hold the old path.
    for attempt in range(4):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 3:
                raise
            time.sleep(0.1)


def save(path, obj):
    data = obj if isinstance(obj, str) else json.dumps(obj, indent=2, ensure_ascii=True, allow_nan=False)
    atomic(path, lambda f: f.write((data + "\n").encode()))


def append_line(path, obj):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, separators=(",", ":"), allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def new_run(base, mode):
    run = base / (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + mode + "-" + uuid4().hex[:8]
    )
    run.mkdir(parents=True, exist_ok=False)
    return run


class Reports:
    def __init__(self, root, sources):
        self.root, self.sources = root, sources
        self.current = None
        self.by_date = {}
        self.latest = None
        self.published = 0

    def feed(self, rows):
        for r in rows:
            day = r["ts_local"] // DAY
            if self.current != day:
                if self.current is not None:
                    self.publish("day_closed")
                self.current = day
                if day not in self.by_date:
                    self.by_date[day] = Day(r, self.sources)
                # Keep yesterday in case of a backwards wall-clock step.
                for old in list(self.by_date):
                    if old < day - 1:
                        del self.by_date[old]
            self.by_date[day].observe(r)

    def publish(self, phase):
        if self.current is None:
            return None
        out = self.by_date[self.current].result(self.root.name, phase)
        name = utc(self.current * DAY)[:10]
        base = self.root / "reports"
        save(base / (name + ".json"), out)
        save(base / (name + ".html"), render(out))
        self.latest = out
        self.published = time.monotonic()
        return out


class Disk:
    """One thread owns this instance once recording starts."""

    def __init__(self, root, sources, minimum_gb):
        self.root = root
        self.parts = 0
        self.total = self.bytes = self.market = 0
        self.minimum = minimum_gb * 1_000_000_000
        self.reports = Reports(root, sources)
        self.counts = Counter()
        self.free_bytes = self.free()

    def free(self):
        return shutil.disk_usage(self.root).free

    def part(self, rows):
        hour = utc(rows[0]["ts_local"])
        rel = (
            Path("data")
            / ("date=" + hour[:10])
            / ("hour=" + hour[11:13])
            / f"part-{self.parts+1:09d}.parquet"
        )
        path = self.root / rel
        # Short chunks bound time holding the Python interpreter during conversion.
        batches = [
            pa.RecordBatch.from_pylist(rows[i : i + 512], schema=SCHEMA)
            for i in range(0, len(rows), 512)
        ]
        table = pa.Table.from_batches(batches)
        atomic(
            path,
            lambda f: pq.write_table(
                table,
                f,
                compression="zstd",
                compression_level=3,
                write_page_checksum=True,
                use_dictionary=[
                    n
                    for n in SCHEMA.names
                    if n
                    not in (
                        "raw",
                        "detail",
                        "recv_seq",
                        "recv_mono_ns",
                        "ts_local",
                        "ts_utc_est",
                        "trade_uid",
                        "frame_id",
                        "ts_exchange",
                        "exchange_seq",
                        "checksum",
                    )
                ],
                write_statistics=[
                    "recv_seq",
                    "ts_local",
                    "recv_mono_ns",
                    "channel",
                    "venue",
                    "snapshot",
                ],
            ),
        )
        size = path.stat().st_size
        append_line(
            self.root / "parts.jsonl",
            dict(
                file=rel.as_posix(),
                rows=len(rows),
                first=rows[0]["recv_seq"],
                last=rows[-1]["recv_seq"],
                bytes=size,
                sha256=digest(path),
            ),
        )
        system = [r for r in rows if r["channel"] == "system"]
        if system:
            with (self.root / "journal.jsonl").open("a", encoding="utf-8") as j:
                for r in system:
                    j.write(json.dumps({k: v for k, v in r.items() if v is not None}) + "\n")
        self.total += len(rows)
        self.market += len(rows) - len(system)
        self.bytes += size
        self.parts += 1
        self.counts.update(r["venue"] + "." + r["channel"] for r in rows if r["channel"] != "system")
        self.reports.feed(rows)

    def write(self, rows, phase):
        pos, h = 0, None
        for i, r in enumerate(rows):
            hour = r["ts_local"] // 3_600_000_000
            if h != hour:
                if i:
                    self.part(rows[pos:i])
                h, pos = hour, i
        if rows:
            self.part(rows[pos:])
        self.free_bytes = self.free()
        if (
            phase != "running"
            or not self.reports.latest
            or time.monotonic() - self.reports.published >= 60
        ):
            self.reports.publish(phase)
        save(
            self.root / "heartbeat.json",
            dict(
                phase=phase,
                sealed_rows=self.total,
                market_rows=self.market,
                counts=dict(self.counts),
                parts=self.parts,
                parquet_bytes=self.bytes,
                free_bytes=self.free_bytes,
                last_utc=(
                    utc(self.reports.by_date[self.reports.current].end_wall)
                    if self.reports.current is not None
                    else None
                ),
            ),
        )


class Writer:
    """Bounded backlog. Never silently drop accepted rows or block on file I/O."""

    def __init__(self, disk, flush_seconds, *, batch_size=8192, max_batches=8):
        self.disk = disk
        self.error = None
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="seal")
        self.pending, self.futures = [], []
        self.max_batches = max_batches
        self.count, self.batch_size = 0, batch_size
        self.interval, self.last_flush = flush_seconds, time.monotonic()

    def poll(self):
        while self.futures and self.futures[0].done():
            self.futures.pop(0).result()
        if self.pending and time.monotonic() - self.last_flush >= self.interval:
            self.flush()

    def append(self, r):
        self.count += 1
        r["recv_seq"] = self.count
        self.pending.append(r)
        if len(self.pending) >= self.batch_size:
            self.flush()

    def flush(self, phase="running"):
        while self.futures and self.futures[0].done():
            self.futures.pop(0).result()
        if len(self.futures) >= self.max_batches and phase == "running":
            raise RuntimeError(
                f"writer backlog reached {self.max_batches} batches; stopping to protect receipt times"
            )
        self.futures.append(self.worker.submit(self._seal, self.pending, phase))
        self.pending, self.last_flush = [], time.monotonic()

    def _seal(self, rows, phase):
        # Later queued batches must not appear after a failed batch.
        if self.error is not None:
            raise RuntimeError("prior write failed") from self.error
        try:
            self.disk.write(rows, phase)
        except Exception as exc:
            self.error = exc
            raise

    def finish(self, phase):
        try:
            self.flush(phase)
            for f in self.futures:
                f.result()
        finally:
            self.worker.shutdown(wait=True)
        if self.count != self.disk.total:
            raise RuntimeError(f"row mismatch {self.count} vs {self.disk.total}")


def resolve(root):
    if (root / "run.json").is_file():
        return root
    candidates = [p.parent for p in root.glob("*/run.json")]
    if not candidates:
        raise ValueError(f"No recording found under {root}")
    return max(candidates, key=lambda p: (p / "run.json").stat().st_mtime_ns)


def verify(root, rebuild=False):
    """Read the pages, validate order and compare every hash and event count."""
    meta = json.loads((root / "run.json").read_text())
    if rebuild and meta["phase"] == "running":
        raise ValueError("Use verify without --rebuild for a running capture")
    reports = Reports(root, markets(meta["perp"])) if rebuild else None
    total, market, last, parts = 0, 0, -1, set()
    counts = Counter()
    for line in (root / "parts.jsonl").read_text().splitlines():
        e = json.loads(line)
        file = root / e["file"]
        if not file.resolve().is_relative_to(root.resolve()) or file.suffix != ".parquet":
            raise ValueError("Unexpected manifest path")
        if file in parts or file.stat().st_size != e["bytes"] or digest(file) != e["sha256"]:
            raise ValueError(f"Duplicate or damaged part: {file}")
        parts.add(file)
        tbl = pq.ParquetFile(file, page_checksum_verification=True).read()
        tbl.validate(full=True)
        if (
            not tbl.schema.equals(SCHEMA)
            or len(tbl) != e["rows"]
            or e["first"] != total + 1
            or e["last"] != total + len(tbl)
        ):
            raise ValueError(f"Invalid schema or part boundaries: {file}")
        cols = ["recv_seq", "recv_mono_ns", "venue", "channel"]
        if reports:
            cols = [
                s
                for s in SCHEMA.names
                if s not in ("raw", "bid_prices", "ask_prices", "bid_sizes", "ask_sizes")
            ]
        rows = tbl.select(cols).to_pylist()
        for r in rows:
            total += 1
            if r["recv_seq"] != total or r["recv_mono_ns"] < last:
                raise ValueError(f"Receipt ordering failed at row {total}")
            last = r["recv_mono_ns"]
            if r["channel"] != "system":
                market += 1
                counts[r["venue"] + "." + r["channel"]] += 1
        if reports:
            reports.feed(rows)
    if parts != set((root / "data").rglob("*.parquet")) or list((root / "data").rglob("*.partial")):
        raise ValueError("Unlisted or partial part. Check the last journal and manifest entries.")
    if not parts:
        raise ValueError("No sealed data")
    if meta["phase"] != "running" and (
        total != meta["sealed_rows"] or market != meta["market_rows"] or counts != meta["counts"]
    ):
        raise ValueError("Run totals differ from sealed data")
    if reports:
        reports.publish(meta["phase"])
    return dict(
        phase=meta["phase"], parts=len(parts), sealed_rows=total, market_rows=market, counts=dict(counts)
    )
