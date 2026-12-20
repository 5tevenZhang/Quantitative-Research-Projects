"""One streaming pass, bounded memory. Only sealed records enter these statistics."""

from collections import Counter
from datetime import datetime, timezone
from math import ceil, log, exp

US = 1_000_000
NS = 1_000_000_000
DAY = 86400 * US
SILENCE = {"book": 5, "ticker": 30, "trade": 60}
CHANNELS = tuple(SILENCE)
BAD = {
    "connection_error",
    "disconnect",
    "checksum_failure",
    "sequence_gap",
    "crossed_book",
    "crossed_ticker",
    "empty_book",
    "invalid_data",
    "missing_snapshot",
    "subscription_error",
    "clock_step",
    "stale_book",
    "socket_timeout",
    "suspended",
    "loop_lag",
    "storage_stop",
    "missing_channel",
    "writer_backlog",
    "feed_error",
    "stale_channel",
    "run_error",
}


def utc(t):
    return (
        datetime.fromtimestamp(t / US, timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def ratio(a, b):
    return round(a / b, 6) if b else None


class Histogram:
    """Log buckets with about 2% relative resolution, values in microseconds."""

    def __init__(self):
        self.bins, self.n, self.maximum = Counter(), 0, 0

    def add(self, x):
        x = max(0, x)
        self.bins[round(log(1 + x) * 50)] += 1
        self.maximum = max(x, self.maximum)
        self.n += 1

    def ms(self, pct):
        remaining = ceil(self.n * pct)
        for key in sorted(self.bins):
            remaining -= self.bins[key]
            if remaining <= 0:
                return round(min(self.maximum, exp(key / 50) - 1) / 1000, 4)
        return None


class Stream:
    def __init__(self, channel):
        self.channel = channel
        self.counts = Counter()
        self.arrival, self.changes = Histogram(), Histogram()
        self.last = self.change = self.session = self.first_wall = self.last_wall = None
        self.worst = 0
        self.active = set()
        self.longest_at = None

    def add(self, r, start):
        m, t = r["recv_mono_ns"], r["ts_local"]
        cnt = self.counts
        cnt["rows"] += 1
        if r.get("snapshot"):
            cnt["snapshots"] += 1
        else:
            cnt["updates"] += 1
        if r.get("bbo_changed"):
            cnt["bbo_changes"] += 1
        if r.get("price_changed"):
            cnt["price_changes"] += 1
        if r.get("id_status") in ("repeat", "older", "jump"):
            cnt["id_" + r["id_status"]] += 1
        if r.get("ts_exchange") is None:
            cnt["no_exchange_time"] += 1
        else:
            if r["ts_exchange"] > t:
                cnt["exchange_ahead_raw"] += 1
            if r.get("ts_utc_est") is not None:
                cnt["referenced"] += 1
                if r["ts_exchange"] > r["ts_utc_est"]:
                    cnt["exchange_ahead_adjusted"] += 1
        if r.get("clock_status") in ("unverified", "disagreement"):
            cnt["no_clock_estimate"] += 1
        if self.first_wall is None:
            self.first_wall = t
        # Same frame can contain many trades. Keep all rows, time distinct frames only.
        self.active.add((t % DAY) // US)
        delta = (m - (self.last if self.last is not None else start)) / NS
        if delta > self.worst:
            self.worst, self.longest_at = delta, self.last_wall
        if delta > SILENCE[self.channel]:
            cnt["silences"] += 1
        if self.session != r["session_id"]:
            self.session, self.change = r["session_id"], None
            cnt["sessions"] += 1
        elif self.last is not None and m != self.last and not r.get("snapshot"):
            self.arrival.add((m - self.last) // 1000)
        if r.get("bbo_changed"):
            if self.change is not None and m != self.change:
                self.changes.add((m - self.change) // 1000)
            self.change = m
        if self.last != m:
            cnt["frames"] += 1
        self.last, self.last_wall = m, t

    def result(self, start, end, start_wall):
        tail = (end - (self.last if self.last is not None else start)) / NS
        c = self.counts
        return dict(
            c,
            rows=c["rows"],
            updates=c["updates"],
            frames=c["frames"],
            bbo_changes=c["bbo_changes"],
            price_changes=c["price_changes"],
            seconds_with_events=len(self.active),
            first=utc(self.first_wall) if self.first_wall is not None else None,
            last=utc(self.last_wall) if self.last_wall is not None else None,
            frames_per_s=ratio(c["frames"] * NS, end - start),
            interarrival_p50_ms=self.arrival.ms(0.5),
            interarrival_p95_ms=self.arrival.ms(0.95),
            bbo_interval_p50_ms=self.changes.ms(0.5),
            bbo_interval_p95_ms=self.changes.ms(0.95),
            max_silence_s=round(max(self.worst, tail), 3),
            worst_silence_start=utc(
                (self.last_wall if tail > self.worst else self.longest_at) or start_wall
            ),
            silences=c["silences"] + int(tail > SILENCE[self.channel]),
            silence_threshold_s=SILENCE[self.channel],
            raw_ahead_fraction=ratio(c["exchange_ahead_raw"], c["rows"] - c["no_exchange_time"]),
            adjusted_ahead_fraction=ratio(c["exchange_ahead_adjusted"], c["referenced"]),
        )


class Comparison:
    """As-of join, only from the current socket. No forward match across disconnects."""

    def __init__(self):
        self.counts = Counter()
        self.session = self.book = self.changed = self.ticker = self.last_book = None
        self.ages = Histogram()

    def add(self, r):
        if r["session_id"] != self.session:
            self.session, self.book, self.ticker, self.changed = r["session_id"], None, None, None
        m = r["recv_mono_ns"]
        bbo = (r["bid_px"], r["ask_px"], r["bid_qty"], r["ask_qty"])
        c = self.counts
        if r["channel"] == "book":
            if self.book != bbo:
                self.changed = m
            self.book, self.last_book = bbo, m
            if self.ticker is not None and r.get("bbo_changed"):
                c["l2_bbo_changes"] += 1
                if r.get("price_changed"):
                    c["l2_price_changes"] += 1
                if self.ticker[:2] != bbo[:2]:
                    c["l2_price_differs_from_last_ticker"] += 1
        elif r["channel"] == "ticker":
            self.ticker = bbo
            if self.book is None or r.get("snapshot"):
                return
            if (m - self.last_book) > SILENCE["book"] * NS:
                c["stale_book_exclusions"] += 1
                return
            c["ticker_updates"] += 1
            c["ticker_bbo_changes"] += int(r.get("bbo_changed") or False)
            c["ticker_price_changes"] += int(r.get("price_changed") or False)
            c["same_price"] += int(self.book[:2] == bbo[:2])
            c["same_price_and_size"] += int(self.book == bbo)
            self.ages.add((m - self.changed) // 1000)

    def result(self):
        c = self.counts
        return dict(
            c,
            ticker_updates=c["ticker_updates"],
            l2_bbo_changes=c["l2_bbo_changes"],
            ticker_bbo_changes=c["ticker_bbo_changes"],
            l2_price_changes=c["l2_price_changes"],
            ticker_price_changes=c["ticker_price_changes"],
            l2_to_ticker_bbo_ratio=ratio(c["l2_bbo_changes"], c["ticker_bbo_changes"]),
            price_agreement=ratio(c["same_price"], c["ticker_updates"]),
            bbo_agreement=ratio(c["same_price_and_size"], c["ticker_updates"]),
            latest_l2_bbo_age_p50_ms=self.ages.ms(0.5),
            latest_l2_bbo_age_p95_ms=self.ages.ms(0.95),
        )


class Day:
    def __init__(self, first, markets):
        self.start, self.start_wall = first["recv_mono_ns"], first["ts_local"]
        self.end, self.end_wall = self.start, self.start_wall
        self.sources = [v.venue for v in markets]
        self.streams = {(v.venue, k): Stream(k) for v in markets for k in v.channels}
        self.pairs = {v.venue: Comparison() for v in markets if "ticker" in v.channels}
        self.events, self.by_venue, self.clock, self.reference = (
            Counter(),
            Counter(),
            Counter(),
            Counter(),
        )
        self.incidents = []
        self.max_abs_offset, self.max_lag = None, 0
        self.first_offset = self.last_offset = None
        self.max_step, self.timed_rows = 0, 0
        self.offset_start, self.offset_end = {}, {}
        self.max_offset_change = 0

    def observe(self, row):
        self.end, self.end_wall = row["recv_mono_ns"], row["ts_local"]
        ch, venue = row["channel"], row["venue"]
        if ch == "system":
            e = row["event"]
            self.events[e] += 1
            if e == "clock_step":
                self.max_step = max(self.max_step, abs(row["metric_us"]))
            if e == "loop_lag":
                self.max_lag = max(self.max_lag, row["metric_us"])
            if e in BAD:
                self.by_venue[venue + "." + e] += 1
                if len(self.incidents) < 40:
                    self.incidents.append(
                        {
                            "time": utc(self.end_wall),
                            "venue": venue,
                            "event": e,
                            "detail": row.get("detail"),
                        }
                    )
            return
        self.clock[row["clock_status"]] += 1
        if row.get("offset_us") is not None:
            value = row["offset_us"]
            self.reference[row["clock_source"]] += 1
            self.timed_rows += 1
            key = str(row.get("clock_segment", 0)) + "/" + row["clock_source"]
            self.offset_start.setdefault(key, value)
            self.offset_end[key] = value
            self.max_offset_change = max(self.max_offset_change, abs(value - self.offset_start[key]))
            if self.first_offset is None:
                self.first_offset = value
            self.last_offset = value
            self.max_abs_offset = max(self.max_abs_offset or 0, abs(value))
        self.streams[venue, ch].add(row, self.start)
        if venue in self.pairs and ch != "trade":
            self.pairs[venue].add(row)

    def result(self, run_id, phase):
        data = {
            v + "." + c: s.result(self.start, self.end, self.start_wall)
            for (v, c), s in self.streams.items()
        }
        missing = [k for k, s in data.items() if not s["updates"]]
        quiet = [k for k, s in data.items() if s["silences"]]
        problems = [
            k for k, s in data.items() if any(s.get("id_" + i) for i in ("repeat", "older", "jump"))
        ]
        books = [s.active for (v, ch), s in self.streams.items() if ch == "book"]
        three = [
            s.active
            for (v, ch), s in self.streams.items()
            if ch == "book" and (v != "kraken_perp_legacy" or "kraken_perp" not in self.sources)
        ]
        alarms = []
        if missing:
            alarms.append("No live updates on " + ", ".join(missing))
        if quiet:
            alarms.append("Long silence on " + ", ".join(quiet))
        if problems:
            alarms.append("Trade ID discontinuities on " + ", ".join(problems))
        if self.by_venue:
            alarms.append(f"{sum(self.by_venue.values())} recorded incidents. Check the incident log.")
        total = sum(self.clock.values())
        if not self.timed_rows:
            alarms.append("No usable clock reference.")
        elif self.clock["ok"] < 0.95 * total:
            alarms.append(
                "Fewer than 95% of rows had a low-delay NTP reference within 50 ms of the host."
            )
        if (self.max_abs_offset or 0) > 50_000:
            alarms.append("Host clock offset exceeded 50 ms.")
        if self.max_offset_change > 50_000:
            alarms.append(
                "Offset drift or measurement variation exceeded 50 ms within one clock segment."
            )
        if phase == "error":
            alarms.append("The recorder did not close cleanly.")
        if phase == "incomplete":
            alarms.append("The run ended with incomplete checks.")
        if not set.intersection(*three):
            alarms.append("No UTC second contained book messages from all three primary markets.")
        return dict(
            run=run_id,
            phase=phase,
            start=utc(self.start_wall),
            last=utc(self.end_wall),
            elapsed_s=round((self.end - self.start) / NS, 3),
            status=("MISSING" if missing else ("REVIEW" if alarms else "OK")),
            alerts=alarms,
            market_rows=total,
            streams=data,
            all_books_active_seconds=len(set.intersection(*books)),
            primary_books_active_seconds=len(set.intersection(*three)),
            ticker_vs_book={k: p.result() for k, p in self.pairs.items()},
            clock=dict(
                rows_by_quality=dict(self.clock),
                rows_by_source=dict(self.reference),
                first_offset_us=self.first_offset,
                last_offset_us=self.last_offset,
                max_abs_offset_us=self.max_abs_offset,
                max_step_us=self.max_step,
                max_offset_change_us=self.max_offset_change,
                last_minus_first_offset_us={
                    k: self.offset_end[k] - v for k, v in self.offset_start.items()
                },
                max_flagged_loop_lag_us=self.max_lag,
                estimated_rows=self.timed_rows,
            ),
            events=dict(self.events),
            incidents_by_source=dict(self.by_venue),
            first_40_incidents=self.incidents,
        )
