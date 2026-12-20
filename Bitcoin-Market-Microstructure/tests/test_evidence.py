"""Independently reconstruct published quantities from aggregate inputs."""

import base64
import re
import sys
import unittest
from pathlib import Path

import nbformat
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from charts import read
from demo import toy
from inference import holm
from pooling import stratified, summarize
from sessions import Design, folds, panel


class Sessions(unittest.TestCase):
    def test_partitions(self):
        t = toy()
        a = panel(t)
        d = t[t.session == "demo_1"]
        pd.testing.assert_frame_equal(a[a.session == "demo_1"], panel(d))
        self.assertLess(abs(a.y).max(), 10)
        self.assertTrue((a.used <= a.time).all())
        self.assertEqual(len(a.groupby(["session", "segment"])), 4)

    def test_quiet(self):
        t = toy().iloc[:150].copy()
        t.loc[75:, "receipt_ms"] += 2000
        self.assertEqual(panel(t).span.nunique(), 2)
        with self.assertRaises(ValueError):
            panel(t.iloc[::-1])
        with self.assertRaises(ValueError):
            Design(horizon_ms=0)

    def test_folds(self):
        t = np.arange(150)
        for tr, te in folds(t, [60, 95, 150], 10):
            self.assertLess(t[tr].max() + 10, t[te].min())


class Evidence(unittest.TestCase):
    def test_counts(self):
        a = read("ticker_capture")
        b = read("coverage")
        q = read("feeds")
        self.assertEqual(
            (a.rows.sum(), a.parts.sum(), a.ahead.sum()), (14955662, 53328, 12786588)
        )
        self.assertEqual(
            (b.rows.sum(), b.market.sum(), b.parts.sum()), (37003204, 36991809, 4529)
        )
        self.assertEqual(q.rows.sum(), b.market.sum())
        self.assertEqual(q.query("channel=='book'").rows.sum(), 36167368)
        self.assertEqual(read("clock_flags").n.sum(), b.rows.sum())
        self.assertEqual(
            (b.validated.sum(), b.backsteps.sum(), b.raw.sum()), (4529, 0, 0)
        )
        self.assertTrue((b.first_part == [1, 2114]).all())
        self.assertAlmostEqual(b.seam_ms.iloc[1], 26.752)
        self.assertEqual(
            q[
                [
                    "nonpositive_or_crossed",
                    "flag_mismatch",
                    "sequence_breaks",
                    "first_without_snapshot",
                ]
            ]
            .sum()
            .sum(),
            0,
        )
        self.assertEqual(read("checksums").checked.sum(), 15070905)
        self.assertEqual(read("checksums").mismatches.sum(), 0)
        self.assertEqual(read("asof_checks").future_receipts.sum(), 0)
        self.assertEqual(read("perp_pairs").same_all.iloc[0], 54384)
        self.assertEqual(read("trade_clock").duplicate_id.sum(), 308)
        self.assertEqual(read("reconnects").event.value_counts()["reconnect"], 3)

    def test_attrition(self):
        for p in (ROOT / "results").glob("*/*.csv"):
            x = pd.read_csv(p)
            if "remaining" in x and "before" in x:
                self.assertTrue((x.before - x.removed == x.remaining).all(), p)
                self.assertTrue((x.removed >= 0).all(), p)
        for r in read("splits").itertuples():
            self.assertEqual(r.train8 + r.test + r.purged8, r.usable)
            self.assertEqual(r.train6 + r.validation + r.purged6, r.train8)

    def test_scores(self):
        t = read("scores")
        self.assertEqual(t.model.str.startswith("ridge_").sum(), 52)
        t = t[t.model.isin(["ols", "ridge", "gbt"])]
        self.assertEqual(len(t), 180)
        for row in read("splits").itertuples():
            s = t[(t.target == row.target) & (t.h == row.h) & (t["sample"] == "all")]
            self.assertEqual(len(s), 3)
            self.assertTrue((s.n == row.test).all())
            np.testing.assert_allclose(s.rmse**2, s.mse)
        self.assertEqual(len(read("columns")), 105)
        self.assertEqual(len(read("ablation_adjusted")), 84)

    def test_pool(self):
        check = read("ticker_verification").query("period=='A1'")
        self.assertEqual(check.max_abs_error.max(), 0)
        self.assertTrue((check.verified_forecasts - check.n == 5).all())
        for h, blocks in read("pooled_blocks").groupby("h"):
            self.assertEqual(len(blocks), 107)
            self.assertGreaterEqual(blocks.n.min(), 20)
            totals = stratified(blocks)
            for model in ("ridge", "tree"):
                p = (
                    read("pooled_scores")
                    .query(
                        "h==@h and model==@model and period=='pooled' and arm=='Pt' and sample=='all'"
                    )
                    .iloc[0]
                )
                self.assertEqual(p.n, totals["n"][0])
                for key, val in summarize(totals, model).items():
                    np.testing.assert_allclose(
                        [p[key], p[key + "_lo"], p[key + "_hi"]],
                        [val[0], *np.quantile(val[1:], [0.025, 0.975])],
                        atol=1e-8,
                    )

    def test_inference(self):
        d = read("families")
        for key, f in d.groupby(["level", "family"]):
            self.assertEqual(len(f), 12)
            np.testing.assert_allclose(f.p_holm, holm(f).p_holm)
        a = d.query(
            "family=='conditional' and level=='depth' and h==5000 and source=='C'"
        )
        np.testing.assert_allclose(
            a.sort_values("target").gain_pct, [2.61649618, 3.82977717]
        )
        np.testing.assert_allclose(a.p_holm, 0.09375)
        for stem in ("ablation_adjusted", "conditional_delay", "detector_adjusted"):
            q = read(stem)
            np.testing.assert_allclose(q.p_holm, holm(q).p_holm)

    def test_matched(self):
        for _, q in read("conditional_delay").groupby(
            ["rule", "source", "target", "h"]
        ):
            self.assertEqual(q.n.nunique(), 1)
            self.assertEqual(set(q.ms), {0, 62, 63, 92, 131, 155, 193, 250, 500})
        self.assertEqual(len(read("conditional_delay")), 216)
        self.assertEqual(
            read("refresh").query("sample=='matched' and h==5").n.nunique(), 1
        )

    def test_decay(self):
        f = (
            read("half_life")
            .query("series=='frozen' and method=='empirical' and category=='strong'")
            .iloc[0]
        )
        self.assertTrue(np.isnan(f.half_ms))
        self.assertAlmostEqual(f.resolved, 0.4845)
        d = read("fits", True).query("method=='linear_crossing' and rule=='p90'")
        np.testing.assert_allclose(d.half_ms, [529.87, 973.61], atol=0.01)

    def test_costs(self):
        q = read("directional").query("complete and trades>0")
        np.testing.assert_allclose(
            q.gross_usd - q.fee * q.turnover_usd / 10000, q.net_usd, atol=1e-6
        )
        np.testing.assert_allclose(q.break_even, 1e4 * q.gross_usd / q.turnover_usd)
        t = read("timing")
        self.assertTrue((t.common <= t.attempts - t.unpriced).all())
        p = read("preprint")
        np.testing.assert_allclose(p.gap, p.left_bp - p.right_bp, atol=1e-8)
        self.assertTrue((p.left + p.right == p.n).all())

    def test_notebooks(self):
        files = list(ROOT.glob("notebooks/*.ipynb"))
        self.assertEqual(len(files), 7)
        images = set()
        for file in files:
            nb = nbformat.read(file, as_version=4)
            nbformat.validate(nb)
            for cell in nb.cells:
                if cell.cell_type == "code":
                    self.assertIsNotNone(cell.execution_count)
                    self.assertTrue(cell.outputs)
                    for output in cell.outputs:
                        self.assertNotEqual(output.output_type, "error")
                        self.assertNotEqual(output.get("name"), "stderr")
                        if "image/png" in output.get("data", {}):
                            images.add(base64.b64decode(output.data["image/png"]))
            self.assertIsNone(
                re.search(
                    r"/workspace/|/mnt/data/|/home/|[A-Z]:\\\\Users", file.read_text()
                )
            )
        self.assertEqual(images, {p.read_bytes() for p in ROOT.glob("figures/*.png")})


if __name__ == "__main__":
    unittest.main()
