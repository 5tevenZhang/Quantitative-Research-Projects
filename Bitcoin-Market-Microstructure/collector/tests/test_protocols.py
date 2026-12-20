import json
import unittest
from zlib import crc32
from recorder.books import Book, FeedFault
from recorder.feeds import Decoder, SPOT, PERP, LEGACY, CB, micros
from tests.frames import frames, decoded, crc


class Protocols(unittest.TestCase):
    def test_expected_subscriptions(self):
        spot = SPOT.subscriptions(25)
        self.assertEqual(spot[1]["params"]["event_trigger"], "bbo")
        self.assertFalse(spot[2]["params"]["snapshot"])
        for msg in PERP.subscriptions(25):
            self.assertEqual(msg["params"]["asset_class"], "derivatives")
            self.assertNotIn("event_trigger", msg["params"])
        self.assertEqual(LEGACY.subscriptions(10)[1]["feed"], "book")
        self.assertEqual(CB.subscriptions(10)[1]["channel"], "level2")

    def test_decimal_scale_and_crc(self):
        # Deliberately include zeros lost by a float-only parser.
        raw = (
            '{"channel":"book","type":"snapshot","data":[{"symbol":"BTC/USD",'
            '"bids":[{"price":99.00,"qty":0.01000}],"asks":[{"price":100.0,"qty":0.0030}],'
            '"checksum":%d}]}'
        ) % crc32(b"10003099001000")
        row = Decoder(SPOT, 10).decode(raw)[0]
        self.assertEqual(row["bid_sizes"], [0.01])

    def test_ten_level_order_and_same_price_overwrite(self):
        for market in (SPOT, PERP):
            d = Decoder(market, 25)
            stream = list(frames(market))
            self.assertEqual(d.decode(json.dumps(stream[0]))[0]["checksum"], crc(2))
            stream[2]["data"][0]["bids"] = [
                dict(price=100, qty=13),
                dict(price=100, qty=4),
                dict(price=1, qty=7),
            ]
            r = d.decode(json.dumps(stream[2]))[0]
            self.assertEqual(r["bid_qty"], 4)
            self.assertTrue(r["bbo_changed"])
            self.assertFalse(r["price_changed"])
            self.assertEqual(len(d.book.bids.entries), 25)
            self.assertNotIn(1, r["bid_prices"])
            stream[2]["data"][0]["checksum"] += 1
            with self.assertRaisesRegex(FeedFault, "CRC32"):
                d.decode(json.dumps(stream[2]))
            self.assertFalse(d.book.ready)
            with self.assertRaisesRegex(FeedFault, "before snapshot"):
                d.decode(json.dumps(stream[2]))

    def test_unbounded_depth_and_zero_removal(self):
        b = Book(2, False)
        b.apply(True, [("bid", 100, 1), ("bid", 99, 2), ("bid", 98, 3), ("ask", 101, 4)])
        r = b.apply(False, [("bid", 100, 0), ("ask", 101, 5)])
        self.assertEqual(r["bid_prices"], [99.0, 98.0])
        self.assertEqual(r["ask_qty"], 5)
        self.assertTrue(r["price_changed"])
        with self.assertRaisesRegex(FeedFault, "crossed"):
            b.apply(False, [("bid", 101, 2)])

    def test_legacy_sequence_and_reseed(self):
        m = list(frames(LEGACY))
        d = Decoder(LEGACY, 25)
        d.decode(json.dumps(m[0]))
        with self.assertRaisesRegex(FeedFault, "sequence"):
            d.decode(json.dumps(dict(m[2], seq=12)))
        with self.assertRaisesRegex(FeedFault, "before snapshot"):
            Decoder(LEGACY, 25).decode(json.dumps(m[2]))
        d.decode(json.dumps(m[0]))
        self.assertEqual(d.decode(json.dumps(m[2]))[0]["bid_qty"], 4)
        self.assertEqual(d.decode(json.dumps(m[4])), [])

    def test_taker_side_and_no_history(self):
        for v in (SPOT, PERP, LEGACY, CB):
            rows = [r for r in decoded(v) if r["channel"] == "trade"]
            self.assertEqual(len(rows), 2 if v in (SPOT, PERP) else 1)
            self.assertTrue(rows[-1]["is_buyer_maker"])
            self.assertEqual(rows[-1]["taker_side"], "sell")
        self.assertEqual(decoded(CB)[-1]["trade_uid"], "124")
        self.assertFalse(decoded(SPOT)[-2]["is_buyer_maker"])

    def test_coinbase_sequence_spans_channels(self):
        for offset in (0, 1, 240):
            with self.subTest(offset=offset):
                d = Decoder(CB, 25)
                rows = []
                for m in frames(CB):
                    m["sequence_num"] += offset
                    rows += d.decode(json.dumps(m))
                self.assertEqual([r["channel"] for r in rows], ["book", "book", "trade"])
                self.assertEqual([r["exchange_seq"] for r in rows], [offset+1, offset+5, offset+6])
                self.assertEqual(d.book.previous, (100.0, 101.0, 4.0, 3.0))
                self.assertEqual(d.cb_count, 7)

    def test_coinbase_real_gap_invalidates_book(self):
        msgs = list(frames(CB))
        d = Decoder(CB, 25)
        for m in msgs[:2]:
            d.decode(json.dumps(m))
        self.assertTrue(d.book.ready)
        with self.assertRaisesRegex(FeedFault, "expected 2, got 5"):
            d.decode(json.dumps(msgs[5]))
        self.assertFalse(d.book.ready)
        fresh = Decoder(CB, 25)
        with self.assertRaisesRegex(FeedFault, "before snapshot"):
            fresh.decode(json.dumps(msgs[5]))
        self.assertEqual(len(decoded(CB)), 3)

    def test_coinbase_control_and_trade_discontinuities(self):
        msgs = list(frames(CB))
        for pos in (2, 3, 4, 5, 6):
            for shift in (-1, 1, -2):
                with self.subTest(pos=pos, shift=shift):
                    d = Decoder(CB, 25)
                    for m in msgs[:pos]:
                        d.decode(json.dumps(m))
                    with self.assertRaisesRegex(FeedFault, "expected"):
                        d.decode(json.dumps(dict(msgs[pos], sequence_num=pos+shift)))
                    self.assertFalse(d.book.ready)

    def test_coinbase_unnumbered_ack_and_missing_data_seq(self):
        msgs = list(frames(CB))
        d = Decoder(CB, 25)
        d.decode(json.dumps(msgs[1]))
        d.decode(json.dumps({"channel":"subscriptions", "events":[]}))
        d.decode(json.dumps(msgs[2]))
        self.assertEqual(d.cb_seq, 2)
        del msgs[5]["sequence_num"]
        with self.assertRaisesRegex(FeedFault, "no sequence_num"):
            d.decode(json.dumps(msgs[5]))
        self.assertFalse(d.book.ready)

    def test_coinbase_multiple_events(self):
        msgs = list(frames(CB))
        d = Decoder(CB,25)
        for m in msgs[:5]:
            d.decode(json.dumps(m))
        data = dict(msgs[5], events=msgs[5]["events"]*2)
        self.assertEqual(len(d.decode(json.dumps(data))), 2)
        self.assertEqual(d.decode(json.dumps(msgs[6]))[0]["exchange_seq"], 6)

    def test_subscribe_rejection_and_wrong_symbol(self):
        for v, raw in [
            (SPOT, '{"success":false}'),
            (CB, '{"type":"error"}'),
            (LEGACY, '{"event":"subscribed_failed"}'),
        ]:
            with self.assertRaises(FeedFault):
                Decoder(v, 10).decode(raw)
        msg = next(frames(PERP))
        msg["data"][0]["symbol"] = "PI_XBTUSD"
        with self.assertRaisesRegex(FeedFault, "instrument"):
            Decoder(PERP, 10).decode(json.dumps(msg))

    def test_epoch(self):
        self.assertEqual(micros("2026-01-01T00:00:00.999999999Z"), 1767225600999999)
        self.assertEqual(micros(1767225600999), 1767225600999000)
