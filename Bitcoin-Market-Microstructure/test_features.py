import unittest
import numpy as np
import pandas as pd
from demo import simulate, split, partitions
from features import SECOND, book_asof, future_returns, make_features, trade_flow


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.grid, self.books, self.trades, self.events = simulate(60)

    def test_quote_tie_and_late_update(self):
        row = self.books["spot"][0].iloc[[0]]
        first = row.assign(ts_local=SECOND, bid_px=99, ask_px=101)
        tied = first.assign(recv_seq=3, bid_px=100, ask_px=102)
        late = first.assign(ts_local=SECOND + 1, bid_px=101, ask_px=103)
        book = book_asof([late, tied, first], self.grid, [(0, True)])
        np.testing.assert_equal(book["mid"][:2], [101, 102])
        self.assertTrue(np.isnan(book["mid"][6]))

    def test_duplicate_trade(self):
        frame = self.trades["spot"]
        original = trade_flow(frame, self.grid, [(0, True)])[0]
        flow, _, stats = trade_flow(pd.concat([frame, frame]), self.grid, [(0, True)])
        np.testing.assert_equal(original, flow)
        self.assertEqual(stats["duplicate_trade_rows"], len(frame))

    def test_reconnect_and_cutoff(self):
        self.events["spot_book"] += [(12 * SECOND, False), (13 * SECOND, True)]
        grid, X, _, spot, _ = make_features(self.grid, self.books, self.trades, self.events)
        y, _ = future_returns(grid, spot, 5, grid[-1], grid[50])
        self.assertTrue(np.isnan(y[9]))
        self.assertTrue(np.isfinite(y[44]))
        self.assertTrue(np.isnan(y[45:]).all())
        train, test = split(grid, X, y, 5, grid[30])
        self.assertEqual(np.flatnonzero(train)[-1], 24)
        self.assertEqual(np.flatnonzero(test)[0], 30)

    def test_chronological_partitions(self):
        grid = np.arange(72 * 3600) * SECOND
        X = np.ones((len(grid), 1))
        y = np.ones(len(grid))
        for h in (5, 30):
            y[-h:] = np.nan
            train, valid, test = partitions(grid, X, y, h)
            self.assertEqual(grid[valid][0], 155520 * SECOND)
            self.assertEqual(grid[test][0], 207360 * SECOND)
            self.assertLess(grid[train][-1] + h * SECOND, grid[valid][0])
            self.assertLess(grid[valid][-1] + h * SECOND, grid[test][0])
            self.assertEqual(test.sum(), 51840 - h)
