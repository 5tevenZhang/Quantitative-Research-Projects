"""Public BTC spot and perpetual feeds, normalized to epoch microseconds."""

import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import quote


SYMBOL = "BTCUSDT"
QUOTE = "bookTicker"
TRADE = "aggTrade"
GAP_US = 30_000_000


@dataclass(frozen=True)
class Feed:
    venue: str
    stream: str
    url: str
    symbol: str = SYMBOL
    channel: str | None = None  # Set for feeds that require a subscription message.

    @property
    def name(self):
        return f"{self.venue}.{self.stream}"

    @property
    def partition_symbol(self):
        return quote(self.symbol, safe="")

    def subscription(self):
        if self.venue == "kraken_spot":
            params = {"channel": self.channel, "symbol": [self.symbol], "snapshot": self.stream == QUOTE}
            if self.stream == QUOTE:
                params["event_trigger"] = "bbo"
            return {"method": "subscribe", "params": params}
        if self.venue == "kraken_perp":
            return {"event": "subscribe", "feed": self.channel, "product_ids": [self.symbol]}
        if self.channel:
            return {"op": "subscribe", "args": [{"channel": self.channel, "instId": self.symbol}]}
        return None


FEEDS = (
    Feed("binance_spot", QUOTE, "wss://stream.binance.com:443/ws/btcusdt@bookTicker"),
    Feed("binance_spot", TRADE, "wss://stream.binance.com:443/ws/btcusdt@aggTrade"),
    Feed("binance_um", QUOTE, "wss://fstream.binance.com/public/ws/btcusdt@bookTicker"),
    Feed("binance_um", TRADE, "wss://fstream.binance.com/market/ws/btcusdt@aggTrade"),
)
OKX_FEEDS = tuple(
    Feed(venue, stream, "wss://ws.okx.com/ws/v5/public", symbol, channel)
    for venue, symbol in (("okx_spot", "BTC-USDT"), ("okx_swap", "BTC-USDT-SWAP"))
    for stream, channel in ((QUOTE, "bbo-tbt"), (TRADE, "trades"))
)
KRAKEN_FEEDS = tuple(
    Feed(venue, stream, url, symbol, channel)
    for venue, url, symbol in (("kraken_spot", "wss://ws.kraken.com/v2", "BTC/USD"),
                               ("kraken_perp", "wss://futures.kraken.com/ws/v1", "PF_XBTUSD"))
    for stream, channel in ((QUOTE, "ticker"), (TRADE, "trade"))
)
VENUES = {"binance": FEEDS, "okx": OKX_FEEDS, "kraken": KRAKEN_FEEDS}


class ServerShutdown(Exception):
    """The venue asked clients to reconnect."""


def integer(value):
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError(f"expected a nonnegative int64, got {value!r}")
    return value


def timestamp_us(value):
    if value is None:
        return None
    return integer(integer(value) * 1000)


def number(value):
    if isinstance(value, bool):
        raise ValueError("unexpected boolean in numeric field")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("nonfinite price or size")
    return result


def quote_fields(update_id, bid, bid_qty, ask, ask_qty):
    bid, ask, bid_qty, ask_qty = map(number, (bid, ask, bid_qty, ask_qty))
    if min(bid, ask, bid_qty, ask_qty) <= 0:
        status = "nonpositive"
    elif ask < bid:
        status = "crossed"
    elif ask == bid:
        status = "locked"
    else:
        status = "ok"
    return dict(update_id=None if update_id is None else integer(update_id), bid_px=bid, ask_px=ask,
                bid_qty=bid_qty, ask_qty=ask_qty, value_status=status)


def trade_fields(agg_id, first, last, price, qty, buyer_maker, match_count=None, source=None):
    if type(buyer_maker) is not bool:
        raise ValueError("invalid aggressor-side flag")
    price, qty = number(price), number(qty)
    first = None if first is None else integer(first)
    last = integer(last)
    if min(price, qty) <= 0:
        status = "nonpositive"
    elif first is not None and last < first:
        status = "reversed_trade_range"
    else:
        status = "ok"
    return dict(agg_id=integer(agg_id), first_trade_id=first, last_trade_id=last,
                price=price, qty=qty, is_buyer_maker=buyer_maker, value_status=status,
                match_count=match_count, trade_source=source)


def binance_row(feed, msg, received_us):
    if msg.get("e") == "serverShutdown":
        raise ServerShutdown("exchange announced a server shutdown")
    if msg.get("s") != feed.symbol:
        raise ValueError("unexpected or missing symbol")
    spot_quote = feed.venue == "binance_spot" and feed.stream == QUOTE
    if msg.get("e") != feed.stream and not (spot_quote and "e" not in msg):
        raise ValueError("unexpected event type")
    row = {
        "ts_local": received_us,
        "ts_exchange": timestamp_us(msg.get("E") if spot_quote else msg["E"]),
        "ts_transaction": timestamp_us(msg.get("T") if spot_quote else msg["T"]),
    }
    if not spot_quote and (row["ts_exchange"] is None or row["ts_transaction"] is None):
        raise ValueError("missing required exchange clock")
    if feed.stream == QUOTE:
        row.update(quote_fields(msg["u"], msg["b"], msg["B"], msg["a"], msg["A"]))
    else:
        row.update(trade_fields(msg["a"], msg["f"], msg["l"], msg["p"], msg["q"], msg["m"]))
    return row


def wire_integer(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    return integer(value)


def okx_rows(feed, msg, received_us):
    event = msg.get("event")
    if event == "error":
        raise RuntimeError(f"OKX subscription rejected: {msg.get('code')} {msg.get('msg')}")
    if event == "notice":
        raise ServerShutdown(str(msg.get("msg", "OKX service notice")))
    arg = msg.get("arg", {})
    if not isinstance(arg, dict) or arg.get("channel") != feed.channel or arg.get("instId") != feed.symbol:
        raise ValueError("unexpected OKX subscription or instrument")
    if event == "subscribe":
        return []
    data = msg["data"]
    if not isinstance(data, list):
        raise ValueError("expected an OKX data array")
    rows = []
    for item in data:
        if not isinstance(item, dict) or item.get("instId", feed.symbol) != feed.symbol:
            raise ValueError("invalid OKX data item or instrument")
        ts = timestamp_us(wire_integer(item["ts"]))
        row = {"ts_local": received_us, "ts_exchange": ts, "ts_transaction": None}
        if feed.stream == QUOTE:
            bid, ask = item["bids"][0], item["asks"][0]
            row.update(quote_fields(wire_integer(item["seqId"]), bid[0], bid[1], ask[0], ask[1]))
        else:
            if item["side"] not in ("buy", "sell"):
                raise ValueError("unknown OKX taker side")
            trade_id = wire_integer(item["tradeId"])
            row["ts_transaction"] = ts
            row.update(trade_fields(trade_id, None, trade_id, item["px"], item["sz"],
                                    item["side"] == "sell", wire_integer(item["count"]), item.get("source")))
        rows.append(row)
    return rows


def decode_frame(feed, raw, received_us):
    if feed.channel and raw in (b"pong", "pong"):
        return []
    msg = json.loads(raw)
    if not isinstance(msg, dict):
        raise ValueError("expected a market-data object")
    if feed.venue.startswith("kraken_"):
        return kraken_rows(feed, msg, received_us)
    if feed.channel:
        return okx_rows(feed, msg, received_us)
    return [binance_row(feed, msg, received_us)]


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
ONE_US = timedelta(microseconds=1)


def kraken_rows(feed, msg, received_us):
    if msg.get("success") is False or msg.get("event") in ("error", "alert"):
        raise RuntimeError(f"Kraken subscription error: {msg.get('error') or msg.get('message')}")
    if feed.venue == "kraken_spot":
        if msg.get("channel") in ("heartbeat", "status") or "method" in msg:
            return []
        if msg.get("channel") != feed.channel:
            raise ValueError("unexpected Kraken spot channel")
        if feed.stream == TRADE and msg.get("type") == "snapshot":
            return []
        items = msg["data"]
    else:
        if "event" in msg or msg.get("feed") in ("trade_snapshot", "heartbeat"):
            return []
        if msg.get("feed") != feed.channel or msg.get("product_id") != feed.symbol:
            raise ValueError("unexpected Kraken derivatives product or channel")
        items = [msg]
    rows = []
    for item in items:
        if feed.venue == "kraken_spot":
            if item["symbol"] != feed.symbol:
                raise ValueError("unexpected Kraken spot instrument")
            dt = datetime.fromisoformat(item["timestamp"])
            ts = (dt - EPOCH) // ONE_US
        else:
            ts = timestamp_us(item["time"])
        row = {"ts_local": received_us, "ts_exchange": ts, "ts_transaction": None}
        if feed.stream == QUOTE:
            spot = feed.venue == "kraken_spot"
            row.update(quote_fields(None, item["bid"], item["bid_qty" if spot else "bid_size"],
                                    item["ask"], item["ask_qty" if spot else "ask_size"]))
            if item.get("suspended"):
                row["value_status"] = "suspended"
        else:
            if item["side"] not in ("buy", "sell"):
                raise ValueError("unknown Kraken taker side")
            event_id = item["trade_id"] if feed.venue == "kraken_spot" else item["seq"]
            row.update(trade_fields(event_id, event_id, event_id, item["price"], item["qty"],
                                    item["side"] == "sell", 1, item.get("type")))
            row["trade_uid"] = item.get("uid", str(event_id))
            row["ts_transaction"] = ts
        rows.append(row)
    return rows


@dataclass
class StreamState:
    high_id: int | None = None
    last_us: int | None = None
    accepted: int = 0
    rejected: int = 0
    connections: int = 0

    def annotate(self, feed, row, session_id, seq):
        event_id = row["update_id" if feed.stream == QUOTE else "agg_id"]
        status = "ok"
        skipped = 0
        if event_id is None:
            status = "unavailable"
        elif self.high_id is None:
            status = "first"
        elif event_id == self.high_id:
            status = "repeat"
        elif event_id < self.high_id:
            status = "older"
        elif not feed.channel and feed.stream == TRADE and event_id > self.high_id + 1:
            status = "jump"
            skipped = event_id - self.high_id - 1
        if event_id is None:
            pass
        elif feed.channel and feed.stream == QUOTE:
            # OKX sequence IDs can reset during maintenance. Each BBO is a full snapshot.
            self.high_id = event_id
        else:
            self.high_id = event_id if self.high_id is None else max(event_id, self.high_id)
        row.update(session_id=session_id, recv_seq=seq, id_status=status,
                   skipped_ids_before=skipped,
                   clock_backstep=self.last_us is not None and row["ts_local"] < self.last_us)
        self.last_us = row["ts_local"]
        self.accepted += 1
