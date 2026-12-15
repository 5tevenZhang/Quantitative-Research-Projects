"""Receive, validate and supervise one independent connection per market feed."""

import asyncio
import json
import random
import signal
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from uuid import uuid4

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .feeds import FEEDS, ServerShutdown, StreamState, decode_frame


def now_us():
    return time.time_ns() // 1000


class Journal:
    def __init__(self, root):
        directory = root / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / f"run-{now_us()}-{uuid4().hex}.jsonl"

    def __enter__(self):
        self.file = self.path.open("x", encoding="utf-8", buffering=1)
        return self

    def __exit__(self, *exc):
        self.file.close()

    def __call__(self, event, **fields):
        line = json.dumps({"event": event, "ts": now_us(), **fields}, separators=(",", ":"))
        print(line, file=self.file, flush=True)
        print(line, file=sys.stderr, flush=True)


def retry_seconds(exc, failures):
    delay = random.uniform(0.8, 1.2) * min(60, 2 ** min(failures - 1, 6))
    response = getattr(exc, "response", None)
    if response is None or response.status_code not in (418, 429, 503):
        return delay
    delay = max(delay, 60 if response.status_code in (418, 429) else 1)
    value = response.headers.get("Retry-After")
    if value:
        try:
            delay = max(delay, float(value))
        except ValueError:
            try:
                until = parsedate_to_datetime(value)
                delay = max(delay, (until - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return delay


async def read_feed(feed, state, sink, log, on_ready, first_timeout, idle_timeout, connect_slot):
    loop = asyncio.get_running_loop()
    failures = 0
    while True:
        session = uuid4().hex
        first_good = None
        try:
            if feed.channel:
                await connect_slot()
            async with connect(feed.url, open_timeout=10, close_timeout=2, ping_interval=20,
                               ping_timeout=20, compression=None, max_queue=64) as socket:
                state.connections += 1
                log("connected", feed=feed.name, session=session)
                if feed.channel:
                    await socket.send(json.dumps(feed.subscription()))
                seq = 0
                deadline = loop.time() + first_timeout
                next_ping = loop.time() + 10
                while True:
                    if loop.time() >= deadline:
                        raise TimeoutError
                    wake_at = min(next_ping, deadline) if feed.venue.startswith("okx_") else deadline
                    try:
                        async with asyncio.timeout_at(wake_at):
                            raw = await socket.recv(decode=False)
                            received_us = now_us()  # Stamp before JSON parsing.
                    except TimeoutError:
                        if wake_at >= deadline:
                            raise
                        await socket.send("ping")
                        next_ping = deadline
                        continue
                    try:
                        rows = decode_frame(feed, raw, received_us)
                    except (ValueError, KeyError, TypeError, IndexError, OverflowError) as exc:
                        state.rejected += 1
                        # A corrupt flood must neither fill the logs nor reset the watchdog.
                        if state.rejected <= 3 or state.rejected & (state.rejected - 1) == 0:
                            log("bad_frame", feed=feed.name, total=state.rejected, error=str(exc)[:180])
                        continue
                    if not rows:
                        continue
                    for row in rows:
                        seq += 1
                        state.annotate(feed, row, session, seq)
                        sink.append(feed, row)
                    deadline = loop.time() + idle_timeout
                    next_ping = loop.time() + 10
                    if first_good is None:
                        first_good = loop.time()
                        log("receiving", feed=feed.name, session=session, received_us=received_us)
                        on_ready()
        except (OSError, WebSocketException, TimeoutError, ServerShutdown, EOFError) as exc:
            response = getattr(exc, "response", None)
            code = getattr(response, "status_code", None)
            if code in (400, 401, 403, 404, 410, 451):
                raise RuntimeError(f"{feed.name}: WebSocket handshake returned HTTP {code}. "
                                   "Check venue availability and the documented stream path.") from exc
            if first_good is not None and loop.time() - first_good >= 30:
                failures = 0
            failures += 1
            wait = retry_seconds(exc, failures)
            if isinstance(exc, TimeoutError):
                reason = "timeout opening the connection or waiting for the first valid frame"
                if first_good is not None:
                    reason = "timeout waiting for the next valid frame"
            else:
                reason = f"{type(exc).__name__}: {exc}"
            log("retry", feed=feed.name, session=session, last_record_us=state.last_us,
                reason=reason[:240], wait_s=round(wait, 2))
            await asyncio.sleep(wait)


def counts(states):
    return {feed.name: {"rows": state.accepted, "rejected": state.rejected,
                        "connections": state.connections, "last_record_us": state.last_us}
            for feed, state in states.items()}


async def heartbeat(states, sink, log):
    while True:
        await asyncio.sleep(30)
        log("heartbeat", feeds=counts(states), pending=sink.count, sealed=sink.sealed)


async def capture(sink, log, *, feeds=FEEDS, seconds=None, check=False, stop=None,
                  first_timeout=15, idle_timeout=30, handle_signals=True):
    loop = asyncio.get_running_loop()
    stop = stop if stop is not None else asyncio.Event()
    signals = []
    states = {feed: StreamState() for feed in feeds}
    next_slot = 0.0

    async def connect_slot():
        nonlocal next_slot
        # OKX caps connection attempts per IP. Reserve slots on the single event loop.
        slot = max(next_slot, loop.time())
        next_slot = slot + 0.40
        await asyncio.sleep(max(0.0, slot - loop.time()))

    def on_ready():
        if check and all(state.accepted for state in states.values()):
            stop.set()

    if handle_signals:
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stop.set)
                signals.append(sig)
            except (NotImplementedError, RuntimeError):
                pass  # asyncio.run handles Ctrl+C on Windows.
    log("run_start", mode="check" if check else "record", duration_s=seconds,
        routes={feed.name: feed.url for feed in feeds})
    writer = asyncio.create_task(sink.run())
    readers = [asyncio.create_task(read_feed(feed, states[feed], sink, log, on_ready,
                                             first_timeout, idle_timeout, connect_slot)) for feed in feeds]
    ticker = asyncio.create_task(heartbeat(states, sink, log))
    stopper = asyncio.create_task(stop.wait())
    workers = [*readers, ticker, stopper]
    try:
        try:
            done, _ = await asyncio.wait([writer, *workers], timeout=seconds,
                                         return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            stopped_us = now_us()
            for task in workers:
                task.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            sink.finish()
            await writer
        missing = [feed.name for feed, state in states.items() if not state.accepted]
        if missing:
            raise RuntimeError("no valid messages from " + ", ".join(missing))
        log("run_end", status="ok", capture_end_us=stopped_us, feeds=counts(states), sealed=sink.sealed)
        return states
    except BaseException as exc:
        log("run_end", status="interrupted" if isinstance(exc, asyncio.CancelledError) else "failed",
            error=f"{type(exc).__name__}: {exc}", capture_end_us=stopped_us,
            feeds=counts(states), sealed=sink.sealed)
        raise
    finally:
        for sig in signals:
            loop.remove_signal_handler(sig)
