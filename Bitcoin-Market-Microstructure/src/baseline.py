"""Verify the fixed estimators and reproduce the sealed evaluation."""

import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from integrity import OUT


def frozen(p):
    with zipfile.ZipFile(p) as z:
        m = z.read("Raven_Final_Submission/frozen/holdout_manifest.json")
        data = z.read("Raven_Final_Submission/frozen/estimators.joblib")
    if (
        hashlib.sha256(m).hexdigest()
        != "fcc7b3f2c53c9c82c34fd17f73ce5f5146fb64d635cf37663af210b5d5a165e2"
    ):
        raise ValueError("unexpected manifest")
    if (
        hashlib.sha256(data).hexdigest()
        != json.loads(m)["protected_files"]["frozen/estimators.joblib"]
    ):
        raise ValueError("unexpected estimator")
    return joblib.load(io.BytesIO(data))


def predict(f, h, x, model="tree"):
    ready = np.isfinite(x).all(1)
    out = np.full(len(x), np.nan)
    m = f[h]
    out[ready] = (
        m["boosted_trees"].predict(x[ready])
        if model == "tree"
        else m["ridge"].predict(m["scaler"].transform(x[ready]))
    )
    return out


def run(archive, old, cache):
    from ticker import EXT, SPLIT, US, load, metric, outcome, verify_legacy

    models = frozen(archive)
    g, x, b, end = load(old, cache)
    z = zipfile.ZipFile(archive)
    ref = pd.read_parquet(
        io.BytesIO(
            z.read("Raven_Final_Submission/final_results/holdout_predictions.parquet")
        )
    )
    stats = []
    for h in (5, 30):
        y, _, _ = outcome(b, g, h * 1000)
        gt = g[g >= SPLIT]
        yt = y[g >= SPLIT]
        for model in ("tree", "ridge"):
            p = predict(models, h, x[g >= SPLIT], model)
            hist = ref[ref.horizon_s == h]
            a = p[np.searchsorted(gt, hist.t_us)]
            col = "boosted_trees" if model == "tree" else "ridge"
            print("archived match", h, model, len(a), np.max(abs(a - hist[col])))
            np.testing.assert_allclose(a, hist[col], atol=1e-10, rtol=0)
            if h == 5 and model == "tree":
                verify_legacy(pd.DataFrame(dict(t_us=gt, prediction=p)))
            for tag, l, r in [("original", SPLIT, EXT), ("extension", EXT, end)]:
                take = (gt >= l) & (gt + h * US < r) & np.isfinite(p + yt)
                stats.append(
                    dict(
                        period=tag,
                        horizon_s=h,
                        model=model,
                        **metric(yt[take], p[take]),
                        verified_forecasts=len(a),
                        max_abs_error=np.max(abs(a - hist[col]))
                    )
                )
    pd.DataFrame(stats).to_csv(OUT / "historical_scores.csv", index=False)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
