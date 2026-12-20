"""Public subscriptions and normalisation. No order or credential code."""

import json
from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from .books import Book, FeedFault, positive, require

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MICRO = timedelta(microseconds=1)


def micros(s):
    if s is None:
        return None
    if type(s) is int:
        require(0 < s < 10**14, "invalid millisecond timestamp")
        return s * 1000
    t = datetime.fromisoformat(s)
    require(t.tzinfo is not None, "missing timezone")
    return (t - EPOCH) // MICRO


@dataclass(frozen=True)
class Market:
    venue: str
    symbol: str
    url: str
    api: str

    @property
    def channels(self):
        return ("book", "trade") if self.api == "coinbase" else ("book", "ticker", "trade")

    def subscriptions(self, depth):
        if self.api == "coinbase":
            return [{"type": "subscribe", "channel": "heartbeats"}] + [
                {"type": "subscribe", "channel": c, "product_ids": [self.symbol]}
                for c in ("level2", "market_trades")
            ]
        if self.api == "legacy":
            return [{"event": "subscribe", "feed": "heartbeat"}] + [
                {"event": "subscribe", "feed": c, "product_ids": [self.symbol]} for c in self.channels
            ]
        out = []
        for i, c in enumerate(self.channels, 1):
            p = dict(channel=c, symbol=[self.symbol], snapshot=c != "trade")
            if c == "book":
                p["depth"] = depth
            if self.api == "unified":
                p["asset_class"] = "derivatives"
            elif c == "ticker":
                p["event_trigger"] = "bbo"
            out.append(dict(method="subscribe", params=p, req_id=i))
        return out


SPOT = Market("kraken_spot", "BTC/USD", "wss://ws.kraken.com/v2", "spot")
PERP = Market("kraken_perp", "PF_XBTUSD", "wss://uws.kraken.com/v2/public", "unified")
LEGACY = Market("kraken_perp_legacy", "PF_XBTUSD", "wss://futures.kraken.com/ws/v1", "legacy")
CB = Market("coinbase_spot", "BTC-USD", "wss://advanced-trade-ws.coinbase.com", "coinbase")


def markets(mode):
    return [SPOT] + {"both": [PERP, LEGACY], "legacy": [LEGACY], "unified": [PERP]}[mode] + [CB]


def sequence(n):
    require(type(n) is int and 0 <= n < 2**63, f"bad sequence {n}")
    return n


def trade(tid, ts, px, qty, side, *, maker=False, seq=None, subtype=None):
    side = side.lower()
    require(side in ("buy", "sell"), f"bad trade side {side}")
    require(ts is not None and tid is not None, "missing trade time or identifier")
    buy_maker = side == ("buy" if maker else "sell")
    return dict(
        channel="trade",
        snapshot=False,
        trade_uid=str(tid),
        ts_exchange=ts,
        ts_transaction=ts,
        price=positive(px),
        qty=positive(qty),
        is_buyer_maker=buy_maker,
        taker_side="sell" if buy_maker else "buy",
        trade_type=subtype,
        exchange_seq=seq,
    )


def kraken_levels(item):
    for side in ("bid", "ask"):
        for v in item.get(side + "s", []):
            yield side, v["price"], v["qty"]


def cb_levels(event):
    for v in event["updates"]:
        side = v["side"].lower()
        yield ("ask" if side == "offer" else side), v["price_level"], v["new_quantity"]


class Decoder:
    def __init__(self, market, depth):
        self.market = market
        self.book = Book(depth, market.api in ("spot", "unified"))
        self.last_ticker = None
        # One Decoder instance per socket. Preserve a short audit trail for failures.
        self.cb_seq = None
        self.cb_recent = deque(maxlen=10)
        self.cb_count = 0
        self.last_trade = None
        self.acks = set()

    def decode(self, raw):
        obj = json.loads(raw, parse_float=Decimal)
        require(isinstance(obj, dict), "non-object frame")
        if (
            obj.get("success") is False
            or obj.get("event") in ("error", "alert", "subscribe_failed", "subscribed_failed")
            or obj.get("type") == "error"
            or obj.get("channel") == "error"
        ):
            raise FeedFault("subscription_error", str(obj)[:400])
        if self.market.api == "coinbase":
            return self.coinbase(obj)
        if self.market.api == "legacy":
            return self.legacy(obj)
        return self.kraken(obj)

    def ticker(self, item, ts, snapshot=False, legacy=False):
        qty = "_size" if legacy else "_qty"
        bbo = tuple(positive(item[k]) for k in ("bid", "ask", "bid" + qty, "ask" + qty))
        require(bbo[0] < bbo[1], "locked or crossed ticker", "crossed_ticker")
        prev, self.last_ticker = self.last_ticker, bbo
        return dict(
            channel="ticker",
            ts_exchange=ts,
            snapshot=snapshot,
            bid_px=bbo[0],
            ask_px=bbo[1],
            bid_qty=bbo[2],
            ask_qty=bbo[3],
            price_changed=not snapshot and prev is not None and prev[:2] != bbo[:2],
            bbo_changed=not snapshot and prev is not None and prev != bbo,
        )

    def trade_id(self, tid):
        sequence(tid)
        if self.last_trade is None:
            status = "first"
        elif tid == self.last_trade:
            status = "repeat"
        elif tid < self.last_trade:
            status = "older"
        elif tid > self.last_trade + 1:
            status = "jump"
        else:
            status = "ok"
        self.last_trade = max(tid, self.last_trade or 0)
        return status

    def kraken(self, m):
        channel = m.get("channel")
        if m.get("method") == "subscribe":
            result = m["result"]
            require(result.get("symbol", self.market.symbol) == self.market.symbol, "wrong subscription")
            require(result.get("depth", self.book.depth) == self.book.depth, "wrong depth")
            self.acks.add(result["channel"])
            return []
        if m.get("method") == "pong" or channel in ("heartbeat", "status"):
            return []
        require(channel in self.market.channels, f"unexpected channel {channel}")
        require(m.get("type") in ("snapshot", "update"), "unknown message type")
        snap = m["type"] == "snapshot"
        if channel == "trade" and snap:
            return []  # historical replay on connect
        rows = []
        for i, d in enumerate(m["data"]):
            require(d["symbol"] == self.market.symbol, "wrong instrument")
            ts = micros(d.get("timestamp"))
            if channel == "book":
                row = self.book.apply(snap and i == 0, kraken_levels(d), checksum=d.get("checksum"))
                row["ts_exchange"] = ts
            elif channel == "ticker":
                row = self.ticker(d, ts, snap)
            else:
                tid = int(d["trade_id"])
                row = trade(tid, ts, d["price"], d["qty"], d["side"], seq=tid, subtype=d.get("ord_type"))
                row["id_status"] = self.trade_id(tid)
            rows.append(row)
        return rows

    def legacy(self, m):
        f = m.get("feed")
        if "event" in m:
            if m["event"] == "subscribed":
                self.acks.add(f)
            else:
                require(m["event"] in ("info", "pong"), str(m)[:300], "subscription_error")
            return []
        if f in ("heartbeat", "trade_snapshot"):
            return []
        require(m.get("product_id") == self.market.symbol, "wrong derivatives instrument")
        if f in ("book_snapshot", "book"):
            snap = f == "book_snapshot"
            if snap:
                changes = kraken_levels(m)
            else:
                require(m["side"] in ("buy", "sell"), "bad derivatives side")
                changes = [("bid" if m["side"] == "buy" else "ask", m["price"], m["qty"])]
            row = self.book.apply(snap, changes, seq=sequence(m["seq"]))
            row["ts_exchange"] = micros(m["timestamp"])
        elif f == "ticker":
            require(not m.get("suspended"), "market suspended", "suspended")
            row = self.ticker(m, micros(m["time"]), self.last_ticker is None, True)
        elif f == "trade":
            tid = sequence(m["seq"])
            row = trade(
                m["uid"],
                micros(m["time"]),
                m["price"],
                m["qty"],
                m["side"],
                seq=tid,
                subtype=m.get("type"),
            )
            row["id_status"] = self.trade_id(tid)
        else:
            raise FeedFault("invalid_data", f"unknown derivatives feed {f}")
        return [row]

    def coinbase(self, m):
        c = m.get("channel")
        # Advanced Trade sequence_num belongs to this connection. Check it
        # before filtering out subscription acknowledgements or heartbeats.
        require(c in ("subscriptions", "l2_data", "level2", "market_trades", "heartbeats"),
                f"unknown Coinbase channel {c}")
        seq = None
        if "sequence_num" in m:
            seq = sequence(m["sequence_num"])
            if self.cb_seq is not None and seq != self.cb_seq + 1:
                self.book.ready = False
                raise FeedFault("sequence_gap",
                                f"Coinbase connection expected {self.cb_seq + 1}, got {seq} ({c}). "
                                f"Previous messages: {', '.join(self.cb_recent)}")
            self.cb_seq = seq
            self.cb_recent.append(f"{seq} {c}")
            self.cb_count += 1
        elif c != "subscriptions":
            self.book.ready = False
            raise FeedFault("sequence_gap", f"Coinbase {c} has no sequence_num")
        if c == "subscriptions":
            for event in m.get("events", []):
                for name in event.get("subscriptions", {}):
                    self.acks.add({"level2": "book", "market_trades": "trade"}.get(name, name))
            return []
        if c == "heartbeats":
            return []
        rows = []
        for event in m["events"]:
            require(event["type"] in ("snapshot", "update"), "bad Coinbase event")
            snap = event["type"] == "snapshot"
            if c == "market_trades":
                if snap:
                    continue
                for d in event["trades"]:
                    require(d["product_id"] == self.market.symbol, "wrong Coinbase trade")
                    row = trade(
                        d["trade_id"],
                        micros(d["time"]),
                        d["price"],
                        d["size"],
                        d["side"],
                        maker=True,
                        seq=seq,
                    )
                    rows.append(row)
            else:
                require(event["product_id"] == self.market.symbol, "wrong Coinbase book")
                # Sequence is per envelope. One envelope can carry several events.
                row = self.book.apply(snap, cb_levels(event))
                row.update(exchange_seq=seq, ts_exchange=micros(m["timestamp"]))
                if not snap:
                    times = (micros(v["event_time"]) for v in event["updates"] if v.get("event_time"))
                    row["ts_transaction"] = max(times, default=None)
                rows.append(row)
        return rows
