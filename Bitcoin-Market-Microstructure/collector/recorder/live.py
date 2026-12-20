"""WebSocket tasks, clock probes, reconnects and an orderly shutdown."""

import asyncio
from collections import Counter
from contextlib import suppress
from dataclasses import asdict
from datetime import datetime, timezone
import json
import platform
import random
import signal
import sys
import time
from uuid import uuid4

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from . import VERSION
from .books import FeedFault
from .clock import Clock, ELAPSED_TIMER, SERVERS, WALL_TIMER, four_times, now, probe
from .feeds import Decoder, markets, micros
from .quality import BAD, utc
from .storage import Disk, Writer, save


class Capture:
    def __init__(self, args, writer, sources):
        self.args, self.writer, self.sources = args, writer, sources
        self.clock = Clock()
        self.updates = Counter()
        self.snapshots, self.active = set(), set()
        self.issues = Counter()
        self.stopping = asyncio.Event()
        self.frame = 0
        self.market_count = 0
        self.deep = set()
        self.step_seen = 0
        self.needs_probe = asyncio.Event()
        self.cb_messages = 0
        self.cb_trace = []
        self.last_clock = None

    def stamp(self, pair):
        stamp, diff = self.clock.stamp(pair)
        if diff or stamp["clock_backstep"]:
            self.step_seen += 1
            self.event(
                "clock_step",
                detail=f"wall minus monotonic change {diff/1000:.3f} ms",
                metric=diff,
                stamp=stamp,
            )
            self.needs_probe.set()
        return stamp

    def event(self, event, venue="recorder", detail="", *, session=None, metric=None, stamp=None):
        stamp = stamp if stamp is not None else self.stamp(now())
        row = dict(
            stamp,
            channel="system",
            event=event,
            venue=venue,
            session_id=session,
            detail=str(detail)[:800],
            metric_us=metric,
        )
        if event == "ntp_unavailable" and self.args.command == "check":
            print(f"NTP probe   {row['detail']}", flush=True)
        if event == "ping_unusable" and self.args.command == "check":
            print(f"Clock ping  {venue} rejected  |  {row['detail']}", flush=True)
        if event in BAD:
            self.issues[event] += 1
            print(f"{utc(stamp['ts_local'])}  {venue}  {event}  {row['detail']}", flush=True)
        self.writer.append(row)

    def clock_sample(self, sample):
        stamp = self.stamp(now())
        self.clock.add(sample)
        if sample.source.startswith("ntp:") and self.args.command == "check":
            print(f"NTP probe   {sample.source[4:]}  offset {sample.offset_us / 1000:+.1f} ms"
                  f"  round trip {sample.rtt_us / 1000:.1f} ms", flush=True)
        self.event(
            "clock_sample", detail=json.dumps(asdict(sample)), metric=sample.offset_us, stamp=stamp
        )

    async def ntp(self):
        while True:
            self.needs_probe.clear()
            values = await asyncio.gather(
                *(asyncio.to_thread(probe, host) for host in SERVERS), return_exceptions=True
            )
            for host, x in zip(SERVERS, values):
                if isinstance(x, Exception):
                    self.event("ntp_unavailable", detail=f"{host}: {x}")
                else:
                    self.clock_sample(x)
            try:
                await asyncio.wait_for(self.needs_probe.wait(), timeout=120)
                await asyncio.sleep(2)
            except TimeoutError:
                pass

    async def connection(self, market, ws, session):
        dec = Decoder(market, self.args.depth)
        for msg in market.subscriptions(self.args.depth):
            await ws.send(json.dumps(msg))
        # The last receipt below comes from now(). Use its elapsed clock here too.
        started = time.perf_counter()
        last = {}
        stale = set()
        ping = None
        next_ping, check_at, req_id = started, started + 1, 100
        while True:
            tick = time.perf_counter()
            if tick >= next_ping and market.api in ("spot", "unified"):
                req_id += 1
                ping = now()
                await ws.send(json.dumps({"method": "ping", "req_id": req_id}))
                next_ping = tick + 20
            if tick >= check_at:
                if tick - last.get("book", started) > 20:
                    raise FeedFault("stale_book", "no book message for 20 s, requesting new snapshot")
                for ch in market.channels:
                    if ch == "book":
                        continue
                    silence = tick - last.get(ch, started)
                    if ch not in last and ch not in dec.acks and silence > 30:
                        raise FeedFault(
                            "missing_channel", f"no acknowledgement or observations for {ch}"
                        )
                    if silence > (60 if ch == "ticker" else 120) and ch not in stale:
                        stale.add(ch)
                        self.event(
                            "stale_channel",
                            market.venue,
                            f"{ch} quiet for {silence:.1f} s",
                            session=session,
                        )
                check_at = tick + 1
            try:
                async with asyncio.timeout(12):
                    raw = await ws.recv()
                pair = now()  # Before JSON parsing, conversion or a disk operation.
            except TimeoutError as exc:
                raise FeedFault("socket_timeout", "no frames for 12 s") from exc
            stamp = self.stamp(pair)
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            if ping is not None and '"pong"' in raw:
                obj = json.loads(raw)
                if obj.get("method") == "pong" and obj.get("req_id") == req_id:
                    try:
                        sample = four_times(
                            market.venue, ping, micros(obj["time_in"]), micros(obj["time_out"]), pair
                        )
                    except (KeyError, TypeError, ValueError) as e:
                        self.event("ping_unusable", market.venue, e, session=session)
                    else:
                        self.clock_sample(sample)
                    ping = None
                    continue
            try:
                before = dec.cb_count
                rows = dec.decode(raw)
                if dec.cb_count > before:
                    self.cb_messages += 1
                    if len(self.cb_trace) < 10:
                        self.cb_trace.append(dec.cb_recent[-1])
                    if self.args.command == "check" and dec.cb_count <= 10:
                        self.event("coinbase_sequence", market.venue, dec.cb_recent[-1],
                                   session=session, stamp=stamp)
            except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError, IndexError) as exc:
                if self.args.raw:
                    self.event("rejected_frame", market.venue, raw[:700], session=session)
                if isinstance(exc, FeedFault):
                    raise
                raise FeedFault("invalid_data", f"{type(exc).__name__}: {exc}") from exc
            if not rows:
                continue
            self.frame += 1
            for i, r in enumerate(rows):
                ch = r["channel"]
                last[ch] = pair[1] / 1e9
                stale.discard(ch)
                if not r["snapshot"]:
                    self.updates[market.venue + "." + ch] += 1
                elif ch == "book":
                    self.snapshots.add(market.venue)
                if ch == "book" and min(len(r["bid_prices"]), len(r["ask_prices"])) >= self.args.depth:
                    self.deep.add(market.venue)
                r.update(
                    stamp,
                    venue=market.venue,
                    symbol=market.symbol,
                    session_id=session,
                    frame_id=self.frame,
                )
                if self.args.raw and not i:
                    r["raw"] = raw
                self.writer.append(r)
                self.market_count += 1
            # Yield even if this socket has a large queue of ready messages.
            if self.frame % 32 == 0:
                await asyncio.sleep(0)

    async def socket(self, market):
        attempts = 0
        while True:
            session = uuid4().hex
            began = time.monotonic()
            self.event("connecting", market.venue, market.url, session=session)
            connected = False
            try:
                async with connect(
                    market.url,
                    open_timeout=10,
                    ping_interval=15,
                    ping_timeout=12,
                    close_timeout=3,
                    max_size=64 * 1024 * 1024,
                    max_queue=64,
                ) as ws:
                    connected = True
                    self.active.add(market.venue)
                    self.event("connected", market.venue, session=session)
                    print(f"Connected   {market.venue}  {market.symbol}", flush=True)
                    await self.connection(market, ws, session)
            except FeedFault as exc:
                self.event(exc.reason, market.venue, exc, session=session)
            except (OSError, WebSocketException, EOFError, TimeoutError) as exc:
                self.event(
                    "disconnect" if connected else "connection_error",
                    market.venue,
                    f"{type(exc).__name__}: {exc}",
                    session=session,
                )
            finally:
                self.active.discard(market.venue)
            attempts = 0 if time.monotonic() - began > 90 else min(attempts + 1, 6)
            delay = min(60, 2**attempts) + random.random()
            self.event("retry", market.venue, f"new subscription in {delay:.2f} s", session=session)
            await asyncio.sleep(delay)

    async def monitor(self):
        start = time.monotonic()
        show = start + 10
        pulse = start + 5
        first_flush = start + 10
        planned = start
        pressure = False
        while True:
            tick = time.monotonic()
            self.writer.poll()
            disk = self.writer.disk
            backlog = len(self.writer.futures)
            if backlog >= self.writer.max_batches - 1 and not pressure:
                self.event("writer_backlog", detail=f"{backlog} batches in flight")
                pressure = True
            if backlog <= 1:
                pressure = False
            if disk.free_bytes < disk.minimum:
                self.event("storage_stop", detail="disk space fell below configured reserve")
                raise RuntimeError("low free space; stopping recording")
            if tick - planned > 0.1:
                delta = round((tick - planned) * 1e6)
                self.event("loop_lag", detail=f"scheduler late by {delta/1000:.1f} ms", metric=delta)
            if tick >= pulse:
                self.event("pulse", detail=",".join(sorted(self.active)))
                pulse = tick + 5
            if tick >= first_flush:
                self.writer.flush()
                first_flush = float("inf")
            if tick >= show:
                sample, state = self.clock.select(time.perf_counter_ns())
                timing = (
                    f"{sample.offset_us/1000:+.1f} ms ({sample.source})" if sample else "unavailable"
                )
                missing = [
                    v.venue + "." + c
                    for v in self.sources
                    for c in v.channels
                    if not self.updates[v.venue + "." + c]
                ]
                waiting = "  waiting: " + ", ".join(missing) if missing else ""
                # Estimate only after every configured stream has been observed.
                rate = ""
                if not missing and disk.market and len(self.active) == len(self.sources):
                    estimate = disk.bytes * 86400 / max(1, tick - start) / 1e9
                    rate = f"  ~{estimate:.1f} GB/day"
                print(
                    f"{tick-start:8.0f}s  sockets {len(self.active)}/{len(self.sources)}  "
                    f"market rows {self.market_count:,}  sealed {disk.market:,}  clock {state} {timing}  "
                    f"free {disk.free_bytes/1e9:.1f} GB{rate}{waiting}",
                    flush=True,
                )
                show = tick + 30
            planned = tick + 0.25
            await asyncio.sleep(0.25)

    async def run(self, seconds):
        tasks = [asyncio.create_task(self.socket(v), name=v.venue) for v in self.sources]
        tasks.append(asyncio.create_task(self.monitor(), name="monitor"))
        if not self.args.no_ntp:
            tasks.append(asyncio.create_task(self.ntp(), name="ntp"))
        stop = asyncio.create_task(self.stopping.wait(), name="stop")
        tasks.append(stop)
        loop = asyncio.get_running_loop()
        signals = {}
        try:
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    signals[sig] = signal.getsignal(sig)
                    signal.signal(sig, lambda *_: loop.call_soon_threadsafe(self.stopping.set))
                except (OSError, ValueError):
                    pass
            done, _ = await asyncio.wait(tasks, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t != stop:
                    t.result()
                    raise RuntimeError(f"{t.get_name()} unexpectedly ended")
            return "stopped" if stop in done else "complete"
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for sig, old in signals.items():
                signal.signal(sig, old)

    def preflight(self):
        failed = []
        for v in self.sources:
            if v.venue not in self.snapshots or v.venue not in self.deep:
                failed.append(v.venue + " needs a valid snapshot and the requested depth")
            for c in v.channels:
                k = v.venue + "." + c
                if not self.updates[k]:
                    failed.append("No live update on " + k)
        hard = {k: v for k, v in self.issues.items() if k not in ("loop_lag", "stale_channel")}
        if hard:
            failed.append("Incidents: " + str(hard))
        sample, quality = self.clock.select(time.perf_counter_ns())
        self.last_clock = dict(quality=quality, sample=asdict(sample) if sample else None)
        if sample is None:
            failed.append(f"Clock {quality}. No reliable current time reference.")
        elif quality == "offset":
            failed.append(f"Clock offset {sample.offset_us/1000:+.1f} ms exceeds the 50 ms limit. "
                          "Sync Windows before repeating the check.")
        return failed


def record(args, root, seconds, *, sources=None):
    sources = sources or markets(args.perp)
    disk = Disk(root, sources, args.min_free_gb)
    if disk.free_bytes < disk.minimum:
        raise RuntimeError(f"Less than {args.min_free_gb:g} GB free on destination drive")
    meta = dict(
        version=VERSION,
        phase="running",
        command=args.command,
        start=utc(now()[0]),
        python=sys.version.split()[0],
        platform=platform.system(),
        timers=dict(wall=WALL_TIMER, elapsed=ELAPSED_TIMER),
        depth=args.depth,
        perp=args.perp,
        raw=args.raw,
        ntp=not args.no_ntp,
        seconds=seconds,
        servers=list(SERVERS) if not args.no_ntp else [],
        sources=[dict(asdict(m), requests=m.subscriptions(args.depth)) for m in sources],
    )
    save(root / "run.json", meta)
    writer = Writer(disk, args.flush_seconds, max_batches=4 if args.depth == 100 or args.raw else 8)
    cap = Capture(args, writer, sources)
    phase, failed = "error", []
    print(f"BTC collector {VERSION}  |  {args.command}  |  {args.perp}", flush=True)
    print(f"Timers      UTC {WALL_TIMER}  |  elapsed {ELAPSED_TIMER}", flush=True)
    print(f"Output      {root.resolve()}", flush=True)
    print(
        f"Depth       {args.depth} levels per side. Press Ctrl+C once to flush and finish.", flush=True
    )
    try:
        cap.event("run_start", detail=args.command)
        phase = asyncio.run(cap.run(seconds))
        if args.command == "check":
            failed = cap.preflight()
            if phase == "stopped":
                failed.append("Preflight interrupted")
            if failed:
                phase = "incomplete"
        else:
            for source in sources:
                for ch in source.channels:
                    key = source.venue + "." + ch
                    if not cap.updates[key]:
                        failed.append("No live update on " + key)
            if failed:
                phase = "incomplete"
    except BaseException as exc:
        meta["error"] = f"{type(exc).__name__}: {exc}"
        with suppress(Exception):
            cap.event("run_error", detail=meta["error"])
        raise
    finally:
        try:
            with suppress(Exception):
                cap.event("run_end", detail=phase)
            writer.finish(phase)
        except BaseException as exc:
            phase = "error"
            meta["write_error"] = str(exc)
            raise
        finally:
            meta.update(
                phase=phase,
                end=utc(now()[0]),
                sealed_rows=disk.total,
                market_rows=disk.market,
                counts=dict(disk.counts),
                parts=disk.parts,
                parquet_bytes=disk.bytes,
                issues=dict(cap.issues),
                checks_failed=failed,
                live_updates=dict(cap.updates),
                expected_streams=sum(len(m.channels) for m in sources),
                coinbase_messages=cap.cb_messages,
                coinbase_first_messages=cap.cb_trace,
                final_check_clock=cap.last_clock,
            )
            save(root / "run.json", meta)
    return meta
