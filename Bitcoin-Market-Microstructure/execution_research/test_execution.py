import unittest
from types import SimpleNamespace
import numpy as np
import pandas as pd
from capture import Stream, US, labels
from execution_simulator import policies, twap_prices, estimate, paired_difference, ROOT
from transaction_costs import touch, sweep, shortfall, round_trip, drawdown


class Accounting(unittest.TestCase):
    def test_touch(self):
        b = SimpleNamespace(
            ask=np.array([101.0]),
            bid=np.array([99.0]),
            aq=np.array([3]),
            bq=np.array([4]),
        )
        p, q = touch(b, [0, 0], np.array([1, -1]))
        np.testing.assert_array_equal(p, [101, 99])
        np.testing.assert_array_equal(q, [3, 4])

    def test_partial(self):
        np.testing.assert_allclose(
            sweep(100.0, 0.25, np.array([1, -1]), 1.0, 10.0), [100.075, 99.925]
        )
        self.assertEqual(sweep(100.0, 1.0, 1, 1.0, 10.0), 100.0)

    def test_same_quote_twap(self):
        p, ok = twap_prices(
            np.full((1, 5), 100.0),
            np.full((1, 5), 0.2),
            np.zeros((1, 5)),
            np.ones(1),
            1.0,
            10.0,
        )
        self.assertAlmostEqual(p[0], 100.08)
        self.assertFalse(ok[0])

    def test_cost_sides_and_fees(self):
        self.assertAlmostEqual(shortfall(101.0, 100.0, 1, 5), 105.05)
        self.assertAlmostEqual(shortfall(99.0, 100.0, -1, 5), 104.95)
        self.assertAlmostEqual(round_trip(100.0, 101.0, 1, 2, 5), 1.799)
        self.assertAlmostEqual(round_trip(101.0, 100.0, -1, 2, 5), 1.799)
        self.assertAlmostEqual(round_trip(101.0, 100.0, 1, 2, 0), -2.0)
        self.assertAlmostEqual(drawdown([-1, 3, -2, -1]), 3.0)

    def test_policy_sign(self):
        slots = policies(
            np.array([2, -2, 1, -1]), np.array([1, 1, -1, -1]), np.zeros(4)
        )["signal"]
        np.testing.assert_array_equal(slots, [0, 4, 4, 0])


class Timing(unittest.TestCase):
    def test_no_future_and_no_stale_after_reconnect(self):
        s = Stream.__new__(Stream)
        s.t = np.array([3, 5, 5, 12, 40])
        s.events = np.array([[1, 1], [8, 0], [10, 1]])
        i, e = s.at(np.array([1, 4, 5, 8, 11, 12, 23, 41]), fresh=10)
        np.testing.assert_array_equal(e, [0, 1, 1, 0, 0, 3, 0, 0])
        np.testing.assert_array_equal(i[1:3], [0, 2])

    def test_labels(self):
        g = np.arange(12) * US
        y = labels(g, np.arange(12.0) + 100, np.array([1] * 6 + [2] * 6))
        self.assertTrue(np.isnan(y[1:6]).all())
        self.assertTrue(np.isnan(y[-5:]).all())
        self.assertAlmostEqual(y[0], 10000 * np.log(1.05))

    def test_resampling(self):
        t = np.array([0, 1, 920]) * US
        np.testing.assert_allclose(
            estimate(t, [0.1, 0.1, 0.1], 0, 1800 * US), [0.1] * 3
        )
        np.testing.assert_allclose(
            paired_difference(t, np.ones(3), t, np.zeros(3), 0, 1800 * US), [1, 1]
        )


class Tables(unittest.TestCase):
    def read(self, name):
        return pd.read_csv(ROOT / "results" / (name + ".csv"))

    def test_capture(self):
        self.assertEqual(self.read("capture").messages.sum(), 14955662)
        self.assertListEqual(list(self.read("forecasts").eligible), [41840, 17093])

    def test_cost_identity(self):
        d = self.read("directional")
        np.testing.assert_allclose(d.net_usd, d.gross_usd - d.fee_usd, atol=1e-8)
        np.testing.assert_allclose(
            d.fee_usd, d.turnover_usd * d.fee_bp_side / 10000, atol=1e-8
        )
        self.assertTrue((d.candidates == d.trades + d.skipped_entry).all())
        self.assertTrue((d.time_in_market <= 1).all())
        self.assertTrue((d.delayed_exit <= d.connection_or_stale_exit).all())
        self.assertTrue((d.drawdown_usd >= 0).all())

    def test_markout_identity(self):
        p = self.read("passive")
        np.testing.assert_allclose(
            p.pretrade_edge_bp - p.adverse_move_bp, p.maker_markout_bp, atol=1e-8
        )

    def test_counterfactual_sides(self):
        paired = (
            self.read("sides")
            .groupby(["period", "lag_ms"])
            .saving_bp.mean()
            .sort_index()
        )
        avg = (
            self.read("timing")
            .query("method=='signal'")
            .set_index(["period", "lag_ms"])
            .saving_bp.sort_index()
        )
        np.testing.assert_allclose(paired, avg, atol=1e-8)

    def test_common_latency_sample(self):
        d = self.read("latency")
        self.assertTrue((d.groupby(["period", "rule"]).n.nunique() == 1).all())
        self.assertTrue((d.displayed_n <= d.n).all())


if __name__ == "__main__":
    unittest.main()
