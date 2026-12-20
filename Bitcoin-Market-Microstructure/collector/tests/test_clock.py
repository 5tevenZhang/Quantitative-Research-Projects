import time
import unittest
from recorder.clock import Clock, Sample, _windows_reader, four_times, now, ntp_pack, ntp_unpack, ntp_reply


class TimeChecks(unittest.TestCase):
    def test_host_timer_uses_same_counter_as_freshness_check(self):
        start = time.perf_counter_ns()
        wall, mono = now()
        self.assertLessEqual(start, mono)
        self.assertLessEqual(mono, time.perf_counter_ns())
        # Detect an epoch or unit error without assuming a synchronized PC.
        self.assertLess(abs(wall - time.time_ns() // 1000), 5_000_000)

    def test_windows_filetime_conversion(self):
        import ctypes
        from ctypes.wintypes import FILETIME

        # Independent known FILETIME values for the Unix epoch and a later instant.
        values = iter((116444736000000000, 134244736001234569))

        def read(buffer):
            result = ctypes.cast(buffer, ctypes.POINTER(FILETIME)).contents
            ticks = next(values)
            result.dwHighDateTime = ticks >> 32
            result.dwLowDateTime = ticks & 0xffffffff

        wall_us = _windows_reader(read)
        self.assertEqual(wall_us(), 0)
        self.assertEqual(wall_us(), 1_780_000_000_123_456)

    def test_short_ping_crossing_coarse_tick_is_still_rejected(self):
        t = 1_780_000_000_000_000
        start = (t, 0)
        for elapsed_us, wall_us in [(15_625, 2000), (2000, 15_625)]:
            with self.assertRaisesRegex(ValueError, "wall/elapsed mismatch"):
                four_times("spot", start, t + 1000, t + 1000, (t + wall_us, elapsed_us * 1000))
        sample = four_times("spot", start, t + 1000, t + 1000, (t + 2000, 2_000_000))
        self.assertEqual((sample.offset_us, sample.rtt_us), (0, 2000))

    def test_clock_step_and_stale_response(self):
        c = Clock()
        c.stamp((8_000_000, 0))
        c.add(Sample("ntp:test", 0, -50, 1100))
        r, _ = c.stamp((9_000_000, 10**9))
        self.assertEqual(r["ts_utc_est"], 8_999_950)
        r, step = c.stamp((5_000_000, 2 * 10**9))
        self.assertEqual(step, -5_000_000)
        self.assertEqual(r["clock_segment"], 1)
        self.assertTrue(r["clock_backstep"])
        self.assertNotIn("ts_utc_est", r)
        c.add(Sample("ntp:test", 10**9, 50, 1100))
        self.assertEqual(c.select(3 * 10**9)[1], "unverified")

    def test_reference_selection_and_expiry(self):
        c = Clock()
        c.add(Sample("kraken_spot", 0, 800, 200))
        self.assertEqual(c.select(10)[1], "kraken_only")
        c.add(Sample("ntp:one", 1, 80_000, 1200))
        self.assertEqual(c.select(10)[1], "offset")
        c.add(Sample("ntp:two", 2, -80_000, 500))
        self.assertEqual(c.select(10)[1], "disagreement")
        self.assertEqual(c.select(181 * 10**9)[1], "unverified")

    def test_symmetric_ntp_and_clock_jump_in_flight(self):
        t = 1_790_000_000_000_000
        self.assertLessEqual(abs(ntp_unpack(ntp_pack(t + 3), t) - t - 3), 1)
        header = bytes([36, 2]) + bytes(22)
        packet = header + ntp_pack(t) + ntp_pack(t + 12_500) + ntp_pack(t + 12_600)
        s = ntp_reply("host", packet, (t, 0), (t + 20100, 20_100_000))
        self.assertAlmostEqual(s.offset_us, 2500, delta=1)
        self.assertAlmostEqual(s.rtt_us, 20_000, delta=1)
        with self.assertRaises(ValueError):
            ntp_reply("host", packet, (t + 1, 0), (t + 20100, 20_100_000))
        with self.assertRaises(ValueError):
            four_times("host", (t, 0), t + 12_500, t + 12_600, (t - 100_000, 20_100_000))

    def test_era_rollover(self):
        t = 2_300_000_000_000_000
        self.assertEqual(ntp_unpack(ntp_pack(t), t), t)

    def test_offset_failure_is_separate_from_network_delay(self):
        c = Clock()
        c.add(Sample("ntp:synthetic", 0, 285200, 157000))
        self.assertEqual(c.select(1)[1], "offset")
        c.add(Sample("ntp:synthetic", 1, 1100, 157000))
        self.assertEqual(c.select(2)[1], "high_rtt")
        c.add(Sample("ntp:synthetic", 2, 1100, 12000))
        self.assertEqual(c.select(3)[1], "ok")

    def test_preflight_fails_even_with_all_channels_if_clock_is_slow(self):
        from types import SimpleNamespace
        from recorder.live import Capture
        from recorder.feeds import markets
        cap = Capture(SimpleNamespace(), None, markets("both"))
        for market in cap.sources:
            cap.snapshots.add(market.venue)
            cap.deep.add(market.venue)
            for channel in market.channels:
                cap.updates[market.venue+"."+channel] = 1
        cap.clock.add(Sample("ntp:synthetic", time.perf_counter_ns(), 285200, 157000))
        failed = cap.preflight()
        self.assertEqual(len(failed), 1)
        self.assertIn("+285.2 ms", failed[0])
        cap.clock.add(Sample("ntp:synthetic", time.perf_counter_ns(), -5000, 45000))
        self.assertEqual(cap.preflight(), [])
