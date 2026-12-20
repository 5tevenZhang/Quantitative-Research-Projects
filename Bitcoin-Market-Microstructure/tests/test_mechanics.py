"""Synthetic mechanics tests and independent aggregate acceptance criteria."""

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import zlib

from checksum import check, crc_table
from decay import half
from execution import sweep
from extract import calculate
from features import H, split
from grid import MS, NS, T, asof, clear
from inference import contrast, holm


class Synthetic(unittest.TestCase):
    def test_receipt_ties_and_delay(self):
        t = np.array([100, 200, 200, 280])
        np.testing.assert_array_equal(
            asof(t, [99, 100, 199, 200, 279]), [-1, 0, 0, 2, 2]
        )
        self.assertEqual(asof(t, 250 - 62), 0)

    def test_no_splice(self):
        self.assertEqual(
            clear(
                [(4, 7), (5, 6), (15, 15)],
                np.array([1, 7, 8, 14, 16]),
                np.array([4, 8, 14, 15, 17]),
            ).tolist(),
            [False, False, True, False, True],
        )

    def test_purging(self):
        for h in H:
            for lag in [0, 250]:
                tr, te = split(np.ones(len(T), bool), h, 21600, 28800, lag)
                self.assertLess(T[tr].max() + (h + lag) * MS, 21600 * NS)
                self.assertGreaterEqual(T[te].min(), 21600 * NS)
                self.assertLess(T[te].max() + (h + lag) * MS, 28800 * NS)

    def test_ladder_snapshot_flow_and_reset(self):
        a = np.tile(np.arange(101.0, 126.0), (3, 1))
        b = 201 - a
        q = np.ones_like(a)
        bid = q.copy()
        bid[1, 0] = 2
        f = calculate(b, bid, a, q, np.array([True, False, True]), np.zeros((4, 25)))
        np.testing.assert_allclose(f[1, :4], [1 / 3, 1 / 11, 1 / 21, 1 / 51])
        np.testing.assert_allclose(f[:, 4:8], [[0] * 4, [1] * 4, [0] * 4])
        self.assertEqual(f[1, 11], 1)
        a[1, 0] = 99
        with self.assertRaises(ValueError):
            calculate(b, bid, a, q, np.array([True, False, True]), np.zeros((4, 25)))

    def test_crc(self):
        a = np.arange(101.0, 111.0)[None, :]
        b = 201 - a
        q = np.ones_like(a)
        s = "".join(str(int(x)) + "1" for x in np.r_[a[0], b[0]])
        crc = np.array([zlib.crc32(s.encode())], dtype=np.int64)
        self.assertEqual(check(a, q, b, q, crc, 1, 1, crc_table()), (0, 0))
        self.assertEqual(check(a, q, b, q, crc + 1, 1, 1, crc_table()), (1, 0))

    def test_fill_capacity(self):
        p = np.array([[99.0, 100.0], [99.0, 100.0]])
        q = np.array([[0.5, 0.5], [0.2, 0.1]])
        v, ok = sweep(p, q, 0.75)
        self.assertAlmostEqual(v[0], 99 + 1 / 3)
        self.assertTrue(np.isnan(v[1]) and not ok[1])
        self.assertAlmostEqual(sweep(p, q, 0.3, 0.5)[0][0], 100)

    def test_half_life_censoring(self):
        self.assertTrue(np.isnan(half(np.array([2.0, 1.01]), np.array([0.0, 2.0]))))
        self.assertAlmostEqual(half(np.array([2.0, 0.0]), np.array([0.0, 2.0])), 1)
        self.assertTrue(np.isnan(half([-1.0, -2.0])))

    def test_inference(self):
        n = 8
        v = contrast(np.arange(n) * 900, np.ones(n), np.zeros(n), np.ones(n))
        self.assertEqual(v["p_sign"], 2 / 256)
        self.assertEqual(v["gain_pct"], 100)
        p = holm(pd.DataFrame({"p_sign": [0.03, 0.01, 0.99]})).p_holm
        np.testing.assert_allclose(p, [0.06, 0.03, 0.99])
