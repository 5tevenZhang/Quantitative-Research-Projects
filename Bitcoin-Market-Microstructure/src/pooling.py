"""Evaluate compatible ticker-based forecasts without creating a continuous return path."""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from audit import NS
from baseline import frozen, predict
from grid import Grid, T, clear, sysinfo
from inference import Ledger, save
from ticker import EXT, SPLIT, US, load, outcome
from transfer import flows, x6


def window(x, n):
    """Require every one-second state from the current index through n seconds later."""
    out = np.zeros(len(x), bool)
    out[: len(x) - n] = (
        np.convolve(x.astype(int), np.ones(n + 1, dtype=int), "valid") == n + 1
    )
    return out


def moments(d):
    """Block sufficient statistics for public evaluation. Compute ranks before aggregation."""
    y = d.y.to_numpy()
    data = {
        "n": np.ones(len(y), int),
        "y_sum": y,
        "y2": y * y,
        "moves": (y != 0).astype(int),
    }
    for k in ("ridge", "tree"):
        p = d[k].to_numpy()
        data.update(
            {
                k + "_sum": p,
                k + "_squares": p * p,
                k + "_cross": p * y,
                k + "_loss": (p - y) ** 2,
                k + "_hits": (p * y > 0).astype(int),
            }
        )
    return (
        pd.DataFrame(data, index=d.index)
        .groupby([d.period, d.block], sort=True)
        .sum()
        .reset_index()
    )


def summarize(u, model):
    n = u["n"]
    x = u[model + "_sum"]
    y = u["y_sum"]
    a = u[model + "_squares"]
    b = u["y2"]
    loss = u[model + "_loss"]
    mse = loss / n
    cov = u[model + "_cross"] - x * y / n
    sl = cov / (a - x * x / n)
    return dict(
        r2=1 - loss / b,
        ic=cov / np.sqrt((a - x * x / n) * (b - y * y / n)),
        rmse=np.sqrt(mse),
        mse=mse,
        accuracy=u[model + "_hits"] / u["moves"],
        slope=sl,
        intercept=(y - sl * x) / n,
    )


def stratified(blocks, B=5000):
    """Keep the number of elapsed bins per evaluation window fixed in each paired draw."""
    rng = np.random.default_rng(1701)
    total = 0
    columns = [k for k in blocks if k not in ("period", "block", "h", "sample", "arm")]
    for name, a in blocks.groupby("period", sort=True):
        v = a[columns].to_numpy(float)
        ix = rng.integers(len(v), size=(B, len(v)))
        total = total + np.vstack([v.sum(axis=0), v[ix].sum(axis=1)])
    return {k: x for k, x in zip(columns, total.T)}


def estimate(d, arm, h, sample, scores, paired, blocks):
    for tag, chunk in list(d.groupby("period")) + [("pooled", d)]:
        a = moments(chunk)
        if tag == "pooled":
            blocks.append(a.assign(h=h, sample=sample, arm=arm))
        draws = stratified(a)
        attr = dict(
            arm=arm,
            h=h,
            sample=sample,
            period=tag,
            n=len(chunk),
            blocks=len(a),
            nonzero=(chunk.y != 0).sum(),
        )

        def stat(vals):
            row = attr.copy()
            for key, q in vals.items():
                row[key], row[key + "_lo"], row[key + "_hi"] = q[0], *np.quantile(
                    q[1:], [0.025, 0.975]
                )
            return row

        for alg in ["ridge", "tree"]:
            r = stat(summarize(draws, alg))
            r.update(model=alg, rank_ic=spearmanr(chunk.y, chunk[alg]).statistic)
            scores.append(r)
        de = draws["ridge_loss"] - draws["tree_loss"]
        paired.append(
            stat(
                dict(
                    delta_r2=de / draws["y2"],
                    gain_pct=100 * de / draws["ridge_loss"],
                    delta_mse=de / draws["n"],
                )
            )
        )


def rows(tag, elapsed, y, x, ok, m, h):
    d = pd.DataFrame(
        dict(
            period=tag,
            t=elapsed[ok],
            block=elapsed[ok] // 900,
            y=y[ok],
            ridge=predict(m, h, x[ok], "ridge"),
            tree=predict(m, h, x[ok], "tree"),
        )
    )
    assert np.isfinite(d[["ridge", "tree", "y"]]).all().all()
    return d


def session_a(old, cache, m):
    grid, x, b, end = load(old, cache)
    info = json.loads((cache / "ingest.json").read_text())
    counts = []
    for k, n in info["counts"].items():
        v = pd.read_parquet(
            cache / (k + ".parquet"), columns=["ts_local", "ts_exchange", "session_id"]
        )
        counts.append(
            dict(
                feed=k,
                rows=n,
                parts=info["parts"][k],
                unique_sessions=v.session_id.nunique(),
                ahead=(v.ts_exchange > v.ts_local).sum(),
                reversals=(v.ts_exchange.diff() < 0).sum(),
                gap_limit_s=5 if "book" in k else 30,
                gaps=(v.ts_local.diff() > (5 if "book" in k else 30) * US).sum(),
            )
        )
    save("ticker_capture", counts)
    output = {}
    log = []
    for h in (5, 30):
        y = outcome(b, grid, h * 1000)[0]
        dev = (grid + h * US < SPLIT) & np.isfinite(y) & np.isfinite(x).all(1)
        for tag, l, r in [("A1", SPLIT, EXT), ("A2", EXT, end)]:
            led = Ledger(tag + "_" + str(h), (grid >= l) & (grid < r), log)
            led.add("target matures before boundary", grid + h * US < r)
            led.add("live midpoint path", np.isfinite(y))
            led.add("complete six features", np.isfinite(x).all(axis=1))
            output[tag, h] = rows(tag, (grid - l) // US, y, x, led.m, m, h)
        log.append(
            dict(
                experiment="A_train_" + str(h),
                step="mature live labels and finite inputs",
                before=int((grid < SPLIT).sum()),
                removed=int((grid < SPLIT).sum() - dev.sum()),
                remaining=int(dev.sum()),
            )
        )
    save("ticker_counts", log)
    return output


def run(cache, oldcache, archive, old):
    m = frozen(archive)
    a = session_a(old, oldcache, m)
    bad = sysinfo(cache)[1]
    k = Grid(cache, "Kt")
    logs = []
    scores = []
    paired = []
    blocks = []
    for name in ["Pt", "Lt"]:
        p = Grid(cache, name)
        x = x6(k.at(), p.at(), flows(cache, "K"), flows(cache, name[0]))
        valid = k.at()["good"] & (k.at()["age"] <= 5000)
        for h in (5, 30):
            led = Ledger(name + "_" + str(h), np.ones(len(T), bool), logs)
            led.add(
                "full lookback and return", (T >= 5 * NS) & (T + h * NS < 36000 * NS)
            )
            led.add("no clock step or stall", clear(bad, T - 5 * NS, T + h * NS))
            for g in (k, p):
                q = g.at()
                led.add(g.feed + " valid BBO", q["good"] & (q["age"] <= 5000))
                led.add(g.feed + " trade history", clear(g.trade_gaps, T - 5 * NS, T))
                led.add(
                    g.feed + " connection",
                    clear(g.breaks, T - 5 * NS, T + (h * NS if g is k else 0)),
                )
            led.add("all spot ticker endpoints", window(valid, h))
            d = rows("B", T // NS, k.ret(h * 1000), x, led.m, m, h)
            # Features, forecasts and labels are already complete inside each observation window.
            d = pd.concat([a["A1", h], a["A2", h], d], ignore_index=True)
            for sample, mask in [
                ("all", np.ones(len(d), bool)),
                ("nonoverlap", d.t % h == 0),
            ]:
                estimate(d.loc[mask], name, h, sample, scores, paired, blocks)
    save("pooled_scores", scores)
    save("pooled_pair", paired)
    save("pooled_blocks", pd.concat(blocks))
    save("pool_counts", logs)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
