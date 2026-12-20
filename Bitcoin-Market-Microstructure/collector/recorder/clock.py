"""Observe clock quality without setting the host clock or reordering receipts."""

from dataclasses import dataclass
import socket
import struct
import sys
import time

NTP_EPOCH = 2_208_988_800
US = 1_000_000
STEP_US = 50_000
LIMIT_US = 50_000
MAX_RTT_US = 500_000
EXPIRY_NS = 180_000_000_000
SERVERS = ("time.cloudflare.com", "time.google.com")
FILETIME_EPOCH = 116_444_736_000_000_000  # 100 ns intervals from 1601 to 1970


def _windows_reader(read):
    """Bind the Windows UTC reader once. Each caller owns its own output buffer."""
    import ctypes
    from ctypes.wintypes import FILETIME

    read.argtypes = [ctypes.POINTER(FILETIME)]
    read.restype = None

    def wall_us():
        stamp = FILETIME()
        read(ctypes.byref(stamp))
        ticks = (stamp.dwHighDateTime << 32) | stamp.dwLowDateTime
        return (ticks - FILETIME_EPOCH) // 10

    return wall_us


def _system_us():
    return time.time_ns() // 1000


def _wall_timer():
    # CPython 3.11/3.12 on Windows can expose coarse UTC and elapsed ticks.
    # Read the current UTC on every call so a real host adjustment stays visible.
    if sys.platform == "win32" and sys.version_info < (3, 13):
        try:
            import ctypes
            precise = ctypes.WinDLL("kernel32").GetSystemTimePreciseAsFileTime
            return _windows_reader(precise), "GetSystemTimePreciseAsFileTime()"
        except (ImportError, AttributeError, OSError):
            return _system_us, time.get_clock_info("time").implementation + " (fallback)"
    return _system_us, time.get_clock_info("time").implementation


_wall_us, WALL_TIMER = _wall_timer()
ELAPSED_TIMER = time.get_clock_info("perf_counter").implementation


def now():
    return _wall_us(), time.perf_counter_ns()


@dataclass(frozen=True)
class Sample:
    source: str
    mono_ns: int
    offset_us: int
    rtt_us: int


def four_times(source, start, t2, t3, end):
    """Local send, remote receive, remote send, local receipt. Offset = remote - host."""
    t1, m1 = start
    t4, m4 = end
    elapsed = (m4 - m1) // 1000
    delay = elapsed - (t3 - t2)
    if elapsed < 0:
        raise ValueError(f"elapsed timer went backwards ({elapsed} us)")
    if abs(t4 - t1 - elapsed) > 5_000:
        raise ValueError(f"wall/elapsed mismatch (wall {t4-t1} us, elapsed {elapsed} us, limit 5000 us)")
    if t3 < t2:
        raise ValueError(f"reversed server timestamps ({t3-t2} us)")
    if delay < -1000 or delay > MAX_RTT_US:
        raise ValueError(f"path delay {delay} us outside [-1000, {MAX_RTT_US}] us")
    return Sample(source, m4, ((t2 - t1) + (t3 - t4)) // 2, max(0, delay))


def ntp_pack(t):
    seconds, us = divmod(t, US)
    return struct.pack("!II", (seconds + NTP_EPOCH) & 0xFFFFFFFF, (us << 32) // US)


def ntp_unpack(buf, near):
    seconds, fraction = struct.unpack("!II", buf)
    near_sec = near // US + NTP_EPOCH
    era = (near_sec - seconds + (1 << 31)) >> 32
    return ((era << 32) + seconds - NTP_EPOCH) * US + ((fraction * US) >> 32)


def ntp_reply(host, data, start, end):
    if (
        len(data) < 48
        or data[0] >> 6 == 3
        or data[0] & 7 != 4
        or (data[0] >> 3) & 7 not in (3, 4)
        or not 1 <= data[1] <= 15
        or data[24:32] != ntp_pack(start[0])
        or not any(data[32:40])
        or not any(data[40:48])
    ):
        raise ValueError("unmatched or unsynchronised NTP reply")
    return four_times(
        "ntp:" + host, start, ntp_unpack(data[32:40], start[0]), ntp_unpack(data[40:48], start[0]), end
    )


def probe(host):
    # UDP in a worker thread. A blocked UDP port does not stall the exchange sockets.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(2.0)
        s.connect((host, 123))
        start = now()
        s.send(b"\x23" + bytes(39) + ntp_pack(start[0]))
        data = s.recv(1024)
        return ntp_reply(host, data, start, now())


class Clock:
    def __init__(self):
        self.last = None
        self.segment = 0
        self.refs = {}
        self.last_step = -1

    def add(self, sample):
        if sample.mono_ns >= self.last_step:
            self.refs[sample.source] = sample

    def select(self, mono):
        samples = [r for r in self.refs.values() if 0 <= mono - r.mono_ns <= EXPIRY_NS]
        # Prefer an independent reference. Kraken ping is only a named fallback.
        ntp = [r for r in samples if r.source.startswith("ntp:")]
        best = min(ntp or samples, key=lambda x: x.rtt_us, default=None)
        if best is None:
            return None, "unverified"
        if any(
            abs(s.offset_us - best.offset_us) > LIMIT_US + (s.rtt_us + best.rtt_us) // 2
            for s in (ntp or samples)
        ):
            return None, "disagreement"
        if abs(best.offset_us) > LIMIT_US:
            return best, "offset"
        if best.rtt_us > 100_000:
            return best, "high_rtt"
        return best, "ok" if ntp else "kraken_only"

    def stamp(self, pair):
        wall, mono = pair
        back, step = False, 0
        if self.last is not None:
            prev, mprev = self.last
            back = wall < prev
            discrepancy = (wall - prev) - (mono - mprev) // 1000
            if abs(discrepancy) >= STEP_US or back:
                step = discrepancy
                self.segment += 1
                self.refs.clear()
                self.last_step = mono
        self.last = pair
        ref, state = self.select(mono)
        out = dict(
            ts_local=wall,
            recv_mono_ns=mono,
            clock_segment=self.segment,
            clock_backstep=back,
            clock_status=state,
        )
        if ref is not None:
            out.update(
                clock_source=ref.source,
                offset_us=ref.offset_us,
                clock_rtt_us=ref.rtt_us,
                ts_utc_est=wall + ref.offset_us,
                clock_age_ms=(mono - ref.mono_ns) // 1_000_000,
            )
        return out, step
