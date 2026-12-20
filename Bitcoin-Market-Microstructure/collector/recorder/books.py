"""State for one instrument on one connection. Each reconnect gets a new book."""

from bisect import bisect_left
from decimal import Decimal
from math import isfinite
from zlib import crc32


class FeedFault(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def require(condition, message, code="invalid_data"):
    if not condition:
        raise FeedFault(code, message)


def positive(x, *, zero=False):
    require(not isinstance(x, bool), "boolean price or quantity")
    n = float(x)
    require(isfinite(n) and (n >= 0 if zero else n > 0), "invalid price or quantity")
    return n


def digits(x):
    # Kraken transmits decimals with significant trailing zeros.
    return format(x, "f").replace(".", "").lstrip("0")


class Side:
    """Sorted keys, best first. Keep the complete book on unbounded streams."""

    def __init__(self, bid):
        self.sign = -1 if bid else 1
        self.keys = []
        self.entries = {}

    def update(self, px, qty, initial, check):
        p = positive(px)
        q = positive(qty, zero=True)
        key = self.sign * p
        if q == 0:
            if key in self.entries:
                del self.entries[key]
                if not initial:
                    self.keys.pop(bisect_left(self.keys, key))
            return
        if not initial and key not in self.entries:
            self.keys.insert(bisect_left(self.keys, key), key)
        # Never convert a binary float back to a decimal for the CRC.
        token = digits(Decimal(px)) + digits(Decimal(qty)) if check else ""
        self.entries[key] = (p, q, token)

    def finish(self, initial, limit):
        if initial:
            self.keys = sorted(self.entries)
        if limit:
            while len(self.keys) > limit:
                del self.entries[self.keys.pop()]
        require(self.keys, "missing side of book", "empty_book")

    def top(self, n):
        return [self.entries[k] for k in self.keys[:n]]


class Book:
    def __init__(self, depth, checked):
        self.depth = depth
        self.checked = checked
        self.ready = False
        self.bids, self.asks = Side(True), Side(False)
        self.seq = None
        self.previous = None

    def apply(self, snapshot, changes, *, checksum=None, seq=None):
        if snapshot:
            self.__init__(self.depth, self.checked)
        else:
            require(self.ready, "delta before snapshot", "missing_snapshot")
            if self.seq is not None:
                require(seq == self.seq + 1, f"book sequence {self.seq} -> {seq}", "sequence_gap")
        # If a check fails the entire connection state is discarded by the caller.
        self.ready = False
        for side, px, qty in changes:
            require(side in ("bid", "ask"), f"bad book side {side}")
            (self.bids if side == "bid" else self.asks).update(px, qty, snapshot, self.checked)
        for side in (self.bids, self.asks):
            side.finish(snapshot, self.depth if self.checked else None)
        bid, ask = self.bids.top(self.depth), self.asks.top(self.depth)
        require(bid[0][0] < ask[0][0], "locked or crossed book", "crossed_book")
        if self.checked:
            buf = "".join(v[2] for v in ask[:10] + bid[:10])
            actual = crc32(buf.encode("ascii")) & 0xFFFFFFFF
            require(
                checksum is not None and actual == int(checksum),
                f"CRC32 expected {checksum}, calculated {actual}",
                "checksum_failure",
            )
        self.ready, self.seq = True, seq
        bbo = (bid[0][0], ask[0][0], bid[0][1], ask[0][1])
        prev, self.previous = self.previous, bbo
        return dict(
            channel="book",
            snapshot=snapshot,
            exchange_seq=seq,
            checksum=checksum,
            bid_px=bbo[0],
            ask_px=bbo[1],
            bid_qty=bbo[2],
            ask_qty=bbo[3],
            price_changed=prev is not None and prev[:2] != bbo[:2],
            bbo_changed=prev is not None and prev != bbo,
            bid_prices=[x[0] for x in bid],
            ask_prices=[x[0] for x in ask],
            bid_sizes=[x[1] for x in bid],
            ask_sizes=[x[1] for x in ask],
        )
