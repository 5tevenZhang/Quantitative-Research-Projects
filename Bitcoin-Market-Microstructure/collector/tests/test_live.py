"""Real loopback WebSockets with synthetic messages. Keep all test traffic local."""

from contextlib import contextmanager, redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from inspect import signature
from io import StringIO
from itertools import count
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch

import pyarrow.parquet as pq
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

from collect import parser
from recorder.feeds import markets
from recorder.live import record
from recorder.storage import verify
from tests.frames import frames


def simulator_connection(uri, **options):
    """Use the real client, restricted to the loopback test server."""
    if not uri.startswith("ws://127.0.0.1:"):
        raise AssertionError("An offline test tried to open a nonlocal socket")
    # websockets 15+ inspects the OS proxy even for ws://127.0.0.1.
    # Version 14 has no proxy parameter and already connects directly.
    if "proxy" in signature(connect).parameters:
        options["proxy"] = None
    return connect(uri, **options)


@contextmanager
def simulator(break_first=False, break_coinbase=False, *, bad_pongs=False):
    by_name = {m.api: m for m in markets("both")}
    connections = []
    errors = []
    # Give both ends a single simulated timeline. Only socket timeouts and
    # freshness checks use real elapsed time. Keep the same counter origin.
    origin = time.perf_counter_ns()
    ticks = count(0, 100)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)

    def local_time():
        us = next(ticks)
        return 1_780_000_000_000_000 + us, origin + us * 1000

    def handler(ws):
        try:
            name = ws.request.path[1:]
            m = by_name[name]
            connections.append(name)
            for expected in m.subscriptions(25):
                if json.loads(ws.recv(timeout=8)) != expected:
                    raise ValueError("unexpected subscription")
            if name in ("spot", "unified"):
                req = json.loads(ws.recv(timeout=8))
                stamp = epoch + timedelta(microseconds=local_time()[0])
                sent = stamp - timedelta(seconds=1) if bad_pongs else stamp
                ws.send(json.dumps(dict(method="pong", req_id=req["req_id"],
                                        time_in=stamp.isoformat(), time_out=sent.isoformat())))
            for msg in frames(m, stamp_us=local_time()[0]):
                if (break_coinbase and name == "coinbase" and connections.count(name) == 1
                        and msg.get("sequence_num") == 3):
                    continue  # drop one acknowledgement, which must invalidate the stream
                if (
                    break_first
                    and name == "legacy"
                    and connections.count(name) == 1
                    and msg.get("feed") == "book"
                ):
                    msg["seq"] += 1
                    ws.send(json.dumps(msg))
                    break
                ws.send(json.dumps(msg))
            ws.recv(timeout=15)
        except ConnectionClosed:
            pass
        except Exception as exc:
            errors.append(exc)

    with serve(handler, "127.0.0.1", 0, close_timeout=1) as srv:
        # serve() has already bound the listening socket before the thread starts.
        port = srv.socket.getsockname()[1]
        sources = [replace(m, url=f"ws://127.0.0.1:{port}/{m.api}") for m in by_name.values()]
        thread = Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            # Restore both real functions on exit, including failed assertions.
            with (patch("recorder.live.connect", new=simulator_connection),
                  patch("recorder.live.now", new=local_time),
                  patch("recorder.live.probe", side_effect=AssertionError("external NTP in test")) as ntp):
                yield sources, connections
                ntp.assert_not_called()
        finally:
            srv.shutdown()
            thread.join(timeout=4)
    if errors:
        raise errors[0]


def diagnostics(root, output, connections):
    """Preserve network and clock evidence before the temporary run is removed."""
    lines = ["Local simulator accepted " + repr(connections)]
    journal = root / "journal.jsonl"
    if journal.exists():
        for line in journal.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event["event"] in {"connection_error", "disconnect", "socket_timeout",
                                  "invalid_data", "subscription_error", "run_error", "clock_step",
                                  "clock_sample", "ping_unusable", "ntp_unavailable"}:
                lines.append(f"{event['venue']} {event['event']}  {event.get('detail', '')}")
    lines.append(output.getvalue()[-1800:])
    return "\n".join(lines)


class Live(unittest.TestCase):
    def test_full_local_preflight(self):
        args = parser().parse_args(
            ["check", "--perp", "both", "--no-ntp", "--raw", "--min-free-gb", ".001"]
        )
        with TemporaryDirectory() as tmp, simulator() as (sources, connections), redirect_stdout(
            StringIO()
        ) as output:
            root = Path(tmp)
            # A call to automatic proxy discovery here is a regression, even
            # on a machine where a local proxy would happen to let traffic pass.
            with patch("urllib.request.proxy_bypass", side_effect=AssertionError("proxy lookup in offline test")):
                result = record(args, root, 4.0, sources=sources)
            info = diagnostics(root, output, connections)
            self.assertEqual(result["checks_failed"], [], info)
            self.assertEqual(result["phase"], "complete", info)
            self.assertFalse(result["ntp"], info)
            self.assertEqual(result["final_check_clock"]["quality"], "kraken_only", info)
            self.assertCountEqual(connections, ["spot", "unified", "legacy", "coinbase"], info)
            self.assertEqual(len(result["counts"]), 11, info)
            self.assertEqual(verify(root)["market_rows"], 20)
            self.assertEqual(result["coinbase_messages"], 7)
            self.assertEqual(result["live_updates"]["coinbase_spot.trade"], 1)
            self.assertEqual(result["live_updates"]["coinbase_spot.book"], 1)
            self.assertEqual(result["coinbase_first_messages"][1], "1 l2_data")
            self.assertEqual(result["coinbase_first_messages"][5], "5 l2_data")
            self.assertEqual(result["expected_streams"], 11)
            rows = [r for p in root.rglob("*.parquet") for r in pq.ParquetFile(p).read().to_pylist()]
            self.assertEqual(sum(bool(r["raw"]) for r in rows), 18)
            samples = [json.loads(r["detail"]) for r in rows if r["event"] == "clock_sample"]
            self.assertCountEqual([s["source"] for s in samples], ["kraken_spot", "kraken_perp"], info)
            self.assertTrue(all(0 < s["rtt_us"] < 10_000 for s in samples), info)
            self.assertTrue(
                any(r["clock_source"] == "kraken_spot" for r in rows)
                or any(r["clock_source"] == "kraken_perp" for r in rows)
            )
            self.assertTrue(all(len(r["ask_prices"]) == 25 for r in rows if r["channel"] == "book"))

    def test_rejected_pongs_fail_preflight_with_all_streams(self):
        args = parser().parse_args(["check", "--perp", "both", "--no-ntp", "--min-free-gb", ".001"])
        with (TemporaryDirectory() as tmp, simulator(bad_pongs=True) as (sources, connections),
              redirect_stdout(StringIO()) as output):
            root = Path(tmp)
            result = record(args, root, 4.0, sources=sources)
            info = diagnostics(root, output, connections)
            self.assertEqual(sum(v > 0 for v in result["live_updates"].values()), 11, info)
            self.assertEqual(result["phase"], "incomplete", info)
            self.assertEqual(result["checks_failed"],
                             ["Clock unverified. No reliable current time reference."], info)
            self.assertIsNone(result["final_check_clock"]["sample"], info)
            self.assertIn("kraken_spot ping_unusable", info)
            self.assertIn("kraken_perp ping_unusable", info)
            self.assertIn("reversed server timestamps", output.getvalue())

    def test_legacy_gap_reconnect_requires_snapshot(self):
        args = parser().parse_args(["record", "--perp", "both", "--no-ntp", "--min-free-gb", ".001"])
        with TemporaryDirectory() as tmp, simulator(True) as (sources, connections), redirect_stdout(
            StringIO()
        ) as output:
            root = Path(tmp)
            with patch("recorder.live.random.random", return_value=0):
                meta = record(args, root, 6.0, sources=sources)
            info = diagnostics(root, output, connections)
            self.assertEqual(connections.count("legacy"), 2, info)
            self.assertEqual(meta["issues"].get("sequence_gap"), 1, info)
            rows = [
                r
                for p in root.rglob("*.parquet")
                for r in pq.ParquetFile(p).read().to_pylist()
                if r["venue"] == "kraken_perp_legacy" and r["channel"] == "book"
            ]
            rows.sort(key=lambda r: r["recv_seq"])
            self.assertEqual([r["exchange_seq"] for r in rows], [10, 10, 11])
            self.assertNotEqual(rows[0]["session_id"], rows[1]["session_id"])
            self.assertEqual(rows[1]["session_id"], rows[2]["session_id"])
            self.assertIn("sequence_gap", (root / "journal.jsonl").read_text())
            self.assertEqual(verify(root)["parts"], meta["parts"])

    def test_coinbase_reconnect_reseeds_before_update(self):
        args = parser().parse_args(["record", "--perp", "both", "--no-ntp", "--min-free-gb", ".001"])
        with TemporaryDirectory() as tmp, simulator(break_coinbase=True) as (sources, connections), redirect_stdout(
            StringIO()
        ) as output:
            root = Path(tmp)
            with patch("recorder.live.random.random", return_value=0):
                meta = record(args, root, 5.5, sources=sources)
            info = diagnostics(root, output, connections)
            self.assertEqual(connections.count("coinbase"), 2, info)
            self.assertEqual(meta["issues"].get("sequence_gap"), 1, info)
            rows = [r for p in root.rglob("*.parquet") for r in pq.ParquetFile(p).read().to_pylist()
                    if r["venue"]=="coinbase_spot" and r["channel"] in ("book","trade")]
            rows.sort(key=lambda r:r["recv_seq"])
            self.assertEqual([r["exchange_seq"] for r in rows], [1,1,5,6])
            self.assertEqual([r["snapshot"] for r in rows], [True, True, False, False])
            self.assertNotEqual(rows[0]["session_id"], rows[1]["session_id"])
            self.assertEqual(rows[1]["session_id"], rows[-1]["session_id"])
            self.assertEqual(meta["live_updates"]["coinbase_spot.trade"],1)
            self.assertIn("expected 3, got 4",(root/"journal.jsonl").read_text())
            self.assertEqual(verify(root)["market_rows"], 21)
