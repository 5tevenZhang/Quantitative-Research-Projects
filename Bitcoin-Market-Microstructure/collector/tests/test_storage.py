from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from recorder.storage import Disk, Writer, save, verify
from recorder.feeds import markets, SPOT
from recorder.quality import Day
from tests.frames import decoded

T0 = int(datetime(2026, 12, 16, tzinfo=timezone.utc).timestamp()) * 10**6


def stamp(row, t, venue="kraken_spot", session="a"):
    return dict(
        row,
        recv_mono_ns=(t + 60_000_000) * 1000,
        ts_local=T0 + t,
        clock_status="ok",
        ts_utc_est=T0 + t,
        clock_source="ntp:test",
        offset_us=0,
        venue=venue,
        session_id=session,
    )


class Storage(unittest.TestCase):
    def test_cross_midnight_rebuild_damage(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            disk = Disk(root, markets("both"), 0.01)
            w = Writer(disk, 10)
            stream = decoded(SPOT)
            w.append(stamp(stream[0], -2_000_000))
            for i, row in enumerate(stream):
                w.append(stamp(row, 10_000 + i * 1000))
            w.append(stamp(dict(channel="system", event="pulse"), 9_000_000))
            w.finish("complete")
            save(
                root / "run.json",
                dict(
                    phase="complete",
                    perp="both",
                    sealed_rows=disk.total,
                    market_rows=disk.market,
                    counts=dict(disk.counts),
                ),
            )
            self.assertEqual(verify(root, rebuild=True)["parts"], 2)
            self.assertEqual(len(list((root / "reports").glob("*.html"))), 2)
            j = json.loads((root / "reports/2026-12-16.json").read_text())
            self.assertEqual(j["status"], "MISSING")
            self.assertEqual(j["streams"]["kraken_spot.book"]["silences"], 1)
            match = j["ticker_vs_book"]["kraken_spot"]
            self.assertEqual(match["bbo_agreement"], 1)
            self.assertEqual(match["l2_to_ticker_bbo_ratio"], 1)
            path = next(root.rglob("*.parquet"))
            with path.open("ab") as f:
                f.write(b"damage")
            with self.assertRaisesRegex(ValueError, "damaged"):
                verify(root)

    def test_no_ticker_match_across_sessions(self):
        rows = decoded(SPOT)
        d = Day(stamp(rows[0], 0), [SPOT])
        for i, r in enumerate(rows):
            d.observe(stamp(r, 1_000_000 * i, session="a" if i < 3 else "b"))
        self.assertEqual(d.pairs[SPOT.venue].result()["ticker_updates"], 0)

    def test_quiet_day_and_report_escaping(self):
        from recorder.report import render

        r = stamp(dict(channel="system", event="connection_error", detail="<script>bad</script>"), 0)
        d = Day(r, [SPOT])
        d.observe(r)
        out = d.result("tmp", "complete")
        self.assertEqual(out["market_rows"], 0)
        self.assertNotIn("<script>", render(out))
        self.assertIn("&lt;script&gt;", render(out))

    def test_writer_error_propagates(self):
        class BadDisk:
            def write(self, *args):
                raise OSError("simulated disk failure")

        w = Writer(BadDisk(), 30)
        w.append({})
        with self.assertRaisesRegex(OSError, "disk failure"):
            w.finish("complete")

    def test_reference_drift_respects_steps(self):
        rows = decoded(SPOT)
        d = Day(stamp(rows[0], 0), [SPOT])
        for i, (offset, segment) in enumerate(((0, 0), (60_000, 0), (-1_000_000, 1))):
            r = stamp(rows[i], i * 1000)
            r.update(clock_segment=segment, offset_us=offset)
            d.observe(r)
        self.assertEqual(d.result("test", "complete")["clock"]["max_offset_change_us"], 60_000)

    def test_reader_and_matching(self):
        from read_data import batches

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            disk = Disk(root, markets("both"), 0.01)
            w = Writer(disk, 30, batch_size=3)
            for i, row in enumerate(decoded(SPOT)):
                w.append(stamp(row, i * 100_000))
            w.finish("complete")
            save(
                root / "run.json",
                dict(
                    phase="complete",
                    perp="both",
                    sealed_rows=disk.total,
                    market_rows=disk.market,
                    counts=dict(disk.counts),
                ),
            )
            tables = list(batches(root, "kraken_spot", "book", columns=["bid_qty", "recv_seq"]))
            self.assertEqual([r["bid_qty"] for t in tables for r in t.to_pylist()], [2.0, 4.0])
            self.assertEqual(list(batches(root, "coinbase_spot", "trade")), [])
