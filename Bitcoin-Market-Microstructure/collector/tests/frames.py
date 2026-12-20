"""Invented BTC/USD messages with small prices, used only on loopback and in tests."""

from datetime import datetime, timedelta, timezone
import json
import time
from zlib import crc32


def crc(bid_size):
    asks = "".join(str(x) + "3" for x in range(101, 111))
    bids = "100" + str(bid_size) + "".join(str(x) + "2" for x in range(99, 90, -1))
    return crc32((asks + bids).encode())


def frames(m, depth=25, *, stamp_us=None):
    if stamp_us is None:
        stamp_us = time.time_ns() // 1000
    stamp = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=stamp_us)
    now = stamp.isoformat().replace("+00:00", "Z")
    t = stamp_us // 1000
    bid = [dict(price=100 - i, qty=2) for i in range(depth)]
    ask = [dict(price=101 + i, qty=3) for i in range(depth)]
    tick = dict(bid=100, ask=101, bid_qty=2, ask_qty=3)
    if m.api in ("spot", "unified"):

        def v2(c, kind, *items):
            return dict(
                channel=c, type=kind, data=[dict(symbol=m.symbol, timestamp=now, **d) for d in items]
            )

        yield v2("book", "snapshot", dict(bids=bid, asks=ask, checksum=crc(2)))
        yield v2("ticker", "snapshot", tick)
        yield v2("book", "update", dict(bids=[dict(price=100, qty=4)], asks=[], checksum=crc(4)))
        yield v2("ticker", "update", dict(tick, bid_qty=4))
        yield v2(
            "trade",
            "update",
            dict(trade_id=1, price=101, qty=1, side="buy"),
            dict(trade_id=2, price=100, qty=2, side="sell"),
        )
    if m.api == "legacy":

        def old(f, **d):
            return dict(feed=f, product_id=m.symbol, **d)

        yield old("book_snapshot", seq=10, timestamp=t, bids=bid, asks=ask)
        yield old("ticker", time=t, bid=100, ask=101, bid_size=2, ask_size=3)
        yield old("book", seq=11, timestamp=t, side="buy", price=100, qty=4)
        yield old("ticker", time=t, bid=100, ask=101, bid_size=4, ask_size=3)
        yield old("trade_snapshot", trades=[{"uid": "historical"}])
        yield old("trade", seq=33, uid="ff00", time=t, price=100, qty=1, side="sell")
    if m.api == "coinbase":

        def cb(chan, typ, n, **d):
            return dict(channel=chan, sequence_num=n, timestamp=now, events=[dict(type=typ, **d)])

        def levels(items, side):
            return [
                dict(side=side, price_level=str(x["price"]), new_quantity=str(x["qty"]), event_time=now)
                for x in items
            ]

        # The book moves from 1 to 5 while other channels use 2, 3 and 4.
        yield cb("subscriptions", "subscriptions", 0, subscriptions={"heartbeats": []})
        yield cb(
            "l2_data",
            "snapshot",
            1,
            product_id=m.symbol,
            updates=levels(bid, "bid") + levels(ask, "offer"),
        )
        yield cb("heartbeats", "update", 2, heartbeat_counter="100")
        yield cb("subscriptions", "subscriptions", 3,
                 subscriptions={"level2": [m.symbol], "market_trades": [m.symbol]})
        yield cb("market_trades", "snapshot", 4, trades=[dict(trade_id="123")])
        yield cb(
            "l2_data", "update", 5, product_id=m.symbol, updates=levels([dict(price=100, qty=4)], "bid")
        )
        yield cb(
            "market_trades",
            "update",
            6,
            trades=[
                dict(
                    product_id=m.symbol, trade_id="124", time=now, side="BUY", price="100.0", size="0.5"
                )
            ],
        )


def decoded(m, depth=25):
    from recorder.feeds import Decoder

    d = Decoder(m, depth)
    return [row for msg in frames(m, depth) for row in d.decode(json.dumps(msg))]
