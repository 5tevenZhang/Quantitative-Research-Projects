"""Hand-built fixtures only. These tests don't contact an exchange."""

import asyncio
import json
import tempfile
import threading
import unittest
from collections import Counter
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pyarrow.parquet as pq
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from collector.__main__ import mark_source, verify_parts
from collector.feeds import FEEDS, KRAKEN_FEEDS, OKX_FEEDS, QUOTE, StreamState, decode_frame
from collector.live import capture
from collector.report import format_report, intersect, load_journals, report, summarize
from collector.storage import HOUR_US, BatchWriter, ParquetStore, atomic_write, capture_lock, part_health


def message(feed, event_id=10):
    if feed.stream == QUOTE:
        data = dict(s="BTCUSDT", u=event_id, b="100", B="2.5", a="101", A="1")
        if feed.venue == "binance_um":
            data.update(e=QUOTE, T=1000, E=1001)
    else:
        data = dict(e="aggTrade", s="BTCUSDT", E=1001, T=1000, a=event_id, p="100", q=".2",
                    f=90, l=97, m=True)
    return data


def fixture(feed, event_id, received_us, state, session="one", **overrides):
    msg = {**message(feed, event_id), **overrides}
    row, = decode_frame(feed, json.dumps(msg), received_us)
    state.annotate(feed, row, session, state.accepted + 1)
    return row


class DataTests(unittest.TestCase):
    def test_clocks_and_trade_side(self):
        spot = fixture(FEEDS[0], 8, 1000123, StreamState())
        self.assertEqual((spot["ts_local"], spot["ts_exchange"], spot["ts_transaction"]),
                         (1000123, None, None))
        for feed in FEEDS[1:]:
            row = fixture(feed, 8, 999999, StreamState())
            self.assertEqual((row["ts_local"], row["ts_exchange"], row["ts_transaction"]),
                             (999999, 1001000, 1000000))
            if feed.stream != QUOTE:
                self.assertIs(row["is_buyer_maker"], True)
            self.assertEqual(part_health([row])["flags"]["exchange_ahead_of_local"], 1)

    def test_quality_flags_and_sequence_semantics(self):
        state = StreamState()
        rows = [fixture(FEEDS[0], 5, 10, state), fixture(FEEDS[0], 100, 30, state, a="100"),
                fixture(FEEDS[0], 100, 35, state, a="99"), fixture(FEEDS[0], 90, 34, state, B="0")]
        flags = part_health(rows)["flags"]
        for name in ("repeat", "older", "clock_backstep", "crossed", "locked", "nonpositive"):
            self.assertEqual(flags[name], 1)
        self.assertNotIn("jump", flags)
        state = StreamState()
        fixture(FEEDS[1], 5, 10, state)
        row = fixture(FEEDS[1], 8, 20, state, "new-connection")
        self.assertEqual((row["id_status"], row["skipped_ids_before"]), ("jump", 2))

    def test_rejects_malformed_data(self):
        cases = [(FEEDS[0], {"s": "ETHUSDT"}), (FEEDS[0], {"b": "NaN"}),
                 (FEEDS[0], {"u": -1}), (FEEDS[1], {"m": "false"}), (FEEDS[2], {"E": None})]
        for feed, change in cases:
            with self.subTest(change=change), self.assertRaises(ValueError):
                fixture(feed, 1, 12, StreamState(), **change)

    def test_okx_control_market_batch_and_contract_size(self):
        feed = OKX_FEEDS[3]
        arg = {"channel": "trades", "instId": "BTC-USDT-SWAP"}
        self.assertEqual(decode_frame(feed, json.dumps({"event": "subscribe", "arg": arg}), 5), [])
        self.assertEqual(decode_frame(feed, "pong", 5), [])
        trade = dict(instId=feed.symbol, tradeId="51", px="101", sz="2.5", ts="1000",
                     count="2", source="0", side="sell")
        data = [trade, {**trade, "tradeId": "77", "side": "buy"}]
        rows = decode_frame(feed, json.dumps(dict(arg=arg, data=data)), 1000777)
        state = StreamState()
        for i, row in enumerate(rows):
            state.annotate(feed, row, "x", i + 1)
            self.assertEqual((row["ts_local"], row["qty"], row["match_count"]), (1000777, 2.5, 2))
            self.assertIsNone(row["first_trade_id"])
            self.assertEqual(row["skipped_ids_before"], 0)
        self.assertEqual([r["is_buyer_maker"] for r in rows], [True, False])
        with self.assertRaises(RuntimeError):
            decode_frame(feed, '{"event":"error","code":"60012","msg":"invalid argument"}', 5)

    def test_hour_midnight_retry_and_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mark_source(root, "binance")
            with self.assertRaises(ValueError):
                mark_source(root, "okx")
            store = ParquetStore(root)
            states = {}
            events = {}
            for feed in FEEDS:
                state = states[feed] = StreamState()
                # 23:59:59.999999 and the next UTC day.
                events[feed] = [fixture(feed, i, 24 * HOUR_US - 1 + i, state) for i in range(2)]
            store.commit(events)
            feed = FEEDS[0]
            store.commit({feed: [fixture(feed, 2, 24 * HOUR_US + 1, states[feed], "restart")]})
            parts = list(root.rglob("*.parquet"))
            self.assertEqual(len(parts), 9)
            self.assertEqual({p.parent.name for p in parts}, {"hour=00", "hour=23"})
            self.assertEqual({p.parent.parent.name for p in parts}, {"date=1970-01-01", "date=1970-01-02"})
            with pq.ParquetFile(parts[0]) as part:
                self.assertEqual(part.metadata.row_group(0).column(0).compression, "ZSTD")
            verify_parts(root, states)
            self.assertEqual(report(root)["streams"][feed.name]["rows"], 3)

    def test_atomic_failure_and_capture_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "part.parquet"
            path.write_bytes(b"prior sealed content")
            def fail(handle):
                handle.write(b"incomplete")
                raise OSError("disk full")
            with self.assertRaises(OSError):
                atomic_write(path, fail)
            self.assertEqual(path.read_bytes(), b"prior sealed content")
            self.assertEqual(list(root.glob("*.partial")), [])
            with capture_lock(root), self.assertRaises(RuntimeError), capture_lock(root):
                pass
            with capture_lock(root):
                pass

    def test_report_counts_internal_startup_and_tail_gaps(self):
        us = 1_000_000
        parts = []
        for feed in FEEDS:
            # A flush splits a healthy socket at 10 s. A new socket starts at 25 s.
            def info(spans):
                return {"spans": spans, "flags": {}, "skipped_agg_ids": 0}
            parts.append((feed.name, 2, 100, info([["a", 5*us, 10*us]])))
            parts.append((feed.name, 4, 200, info([["a", 11*us, 20*us], ["b", 25*us, 35*us]])))
            parts.append((feed.name, 2, 100, info([["b", 70*us, 75*us]])))
        result = summarize(parts, ([0, 80*us], Counter(), Counter(), {}))
        for s in result["streams"].values():
            self.assertEqual((s["gap_count"], s["total_gap_s"], s["longest_gap_s"]), (4, 50, 35))
            self.assertAlmostEqual(s["observed_coverage_pct"], 37.5)
        self.assertAlmostEqual(result["all_four_observed_hours"], 30 / 3600)
        self.assertEqual(intersect([[20, 30], [40, 80]], [[5, 25], [72, 90]]), [[20, 25], [72, 80]])

    def test_crash_journal_keeps_complete_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "logs").mkdir()
            (root / "logs/run-test.jsonl").write_text(
                '{"event":"run_start","ts":1}\n{"event":"retry","feed":"x","ts":5}\n{"event":"',
                encoding="utf-8")
            bounds, retries, _, runs = load_journals(root)
            self.assertEqual((bounds, retries["x"], runs), ([1, 5], 1, {"open_or_unclean": 1}))


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def test_shutdown_flushes_events_received_during_previous_write(self):
        loop = asyncio.get_running_loop()
        writing = asyncio.Event()
        release = threading.Event()
        committed = []
        def commit(batch):
            if not committed:
                loop.call_soon_threadsafe(writing.set)
                if not release.wait(2):
                    raise TimeoutError("test writer did not resume")
            committed.extend(batch[FEEDS[0]])
        sink = BatchWriter(commit, batch_rows=1)
        worker = asyncio.create_task(sink.run())
        sink.append(FEEDS[0], "first")
        await asyncio.wait_for(writing.wait(), 2)
        sink.append(FEEDS[0], "during-write")
        sink.finish()
        release.set()
        await asyncio.wait_for(worker, 2)
        self.assertEqual(committed, ["first", "during-write"])
        self.assertEqual(sink.sealed, 2)

    async def test_no_market_data_fails_even_after_connected(self):
        async def handler(ws):
            await ws.wait_closed()
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            target = replace(FEEDS[0], url=f"ws://127.0.0.1:{port}/")
            with patch("collector.live.connect", partial(connect, proxy=None)), \
                 self.assertRaisesRegex(RuntimeError, "no valid messages"):
                await capture(BatchWriter(lambda _: None), lambda *a, **k: None, feeds=[target],
                              check=True, seconds=.16, first_timeout=.05, handle_signals=False)

    async def test_silent_or_malformed_feed_reconnects_while_others_record(self):
        attempts = Counter()
        events = []
        async def handler(ws):
            i = int(ws.request.path[1:])
            attempts[i] += 1
            if i == 3 and attempts[i] == 1:
                await ws.send('{"bad":"frame"}')
            else:
                await ws.send(json.dumps(message(FEEDS[i])))
            await ws.wait_closed()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            async with serve(handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                feeds = [replace(f, url=f"ws://127.0.0.1:{port}/{i}") for i, f in enumerate(FEEDS)]
                sink = BatchWriter(ParquetStore(root).commit)
                with patch("collector.live.connect", partial(connect, proxy=None)), \
                     patch("collector.live.retry_seconds", return_value=.01):
                    states = await capture(sink, lambda e, **kw: events.append((e, kw)), feeds=feeds,
                                           check=True, seconds=4, first_timeout=.12,
                                           idle_timeout=2, handle_signals=False)
            verify_parts(root, states)
            self.assertEqual([attempts[i] for i in range(4)], [1, 1, 1, 2])
            self.assertEqual(states[feeds[3]].rejected, 1)
            self.assertTrue(any(e == "retry" and k["feed"] == feeds[3].name for e, k in events))

    async def test_disconnect_seam_keeps_replay_and_changes_session(self):
        feed = FEEDS[0]
        attempts = 0
        stop = asyncio.Event()
        captured = []
        async def handler(ws):
            nonlocal attempts
            attempts += 1
            await ws.send(json.dumps(message(feed, 9)))
            if attempts == 1:
                await ws.close()
            else:
                await ws.wait_closed()
        def log(event, **fields):
            if event == "receiving" and attempts == 2:
                stop.set()
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            target = replace(feed, url=f"ws://127.0.0.1:{port}/")
            sink = BatchWriter(lambda batch: captured.extend(batch[target]))
            with patch("collector.live.connect", partial(connect, proxy=None)), \
                 patch("collector.live.retry_seconds", return_value=.01):
                await capture(sink, log, feeds=[target], stop=stop, seconds=4, handle_signals=False)
        self.assertEqual([r["id_status"] for r in captured], ["first", "repeat"])
        self.assertNotEqual(captured[0]["session_id"], captured[1]["session_id"])

    async def test_disk_failure_reaches_supervisor(self):
        async def handler(ws):
            await ws.send(json.dumps(message(FEEDS[0])))
            await ws.wait_closed()
        def fail(_):
            raise OSError("injected disk failure")
        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            feed = replace(FEEDS[0], url=f"ws://127.0.0.1:{port}/")
            with patch("collector.live.connect", partial(connect, proxy=None)), \
                 self.assertRaisesRegex(OSError, "injected disk failure"):
                await capture(BatchWriter(fail, batch_rows=1), lambda *a, **k: None,
                              feeds=[feed], seconds=4, handle_signals=False)


class KrakenTests(unittest.TestCase):
    def test_four_stream_parquet_round_trip(self):
        spot = dict(symbol="BTC/USD", timestamp="2026-12-04T12:00:00.000000Z")
        perp = dict(product_id="PF_XBTUSD", time=1796385600000)
        messages = {
            ("kraken_spot", "ticker"): dict(channel="ticker", type="update", data=[
                dict(**spot, bid=100, ask=101, bid_qty=3, ask_qty=4)]),
            ("kraken_spot", "trade"): dict(channel="trade", type="update", data=[
                dict(**spot, trade_id=42, price=101, qty=2, side="buy")]),
            ("kraken_perp", "ticker"): dict(**perp, feed="ticker", bid=102, ask=103,
                                             bid_size=4, ask_size=5),
            ("kraken_perp", "trade"): dict(**perp, feed="trade", seq=17, uid="trade-17",
                                            price=102, qty=3, side="sell"),
        }
        received = 1796385600000345
        states, batch = {}, {}
        for feed in KRAKEN_FEEDS:
            msg = messages[feed.venue, feed.channel]
            row, = decode_frame(feed, json.dumps(msg), received)
            self.assertEqual(row["ts_exchange"], received - 345)
            self.assertEqual(row["value_status"], "ok")
            if feed.stream == QUOTE:
                self.assertEqual(row["ask_px"] - row["bid_px"], 1)
            else:
                self.assertEqual(row["is_buyer_maker"], feed.venue == "kraken_perp")
                self.assertEqual(row["trade_uid"], "42" if feed.venue == "kraken_spot" else "trade-17")
            states[feed] = StreamState()
            states[feed].annotate(feed, row, "test", 1)
            batch[feed] = [row]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mark_source(root, "kraken")
            ParquetStore(root).commit(batch)
            verify_parts(root, states)
            self.assertEqual(len(list(root.rglob("*.parquet"))), 4)
            self.assertIn("kraken_spot", format_report(report(root)))
