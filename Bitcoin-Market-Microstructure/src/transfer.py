"""Frozen-model transfer. Evaluate fixed estimates with independent feed substitutions."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from audit import NS
from baseline import frozen, predict
from features import sec
from grid import Grid, T, clear, sysinfo
from inference import Ledger, contrast, metrics, save

P90 = 1.4126859889915038


def flows(cache, v):
    d = pd.read_parquet(cache / (v + "prints.parquet"))
    ix = ((d.t.to_numpy() + NS - 1) // NS).astype(int)

    def total(w):
        return np.convolve(np.bincount(ix, weights=w, minlength=len(T)), np.ones(5))[
            : len(T)
        ]

    a = total(d.qty)
    b = total(d.qty * np.where(d.is_buyer_maker, -1.0, 1.0))
    return np.divide(b, a, out=np.zeros_like(b), where=a > 0)


def x6(a, b, c, d):
    return np.column_stack(
        [a["q"], a["sp"], b["q"], 1e4 * np.log(b["mid"] / a["mid"]), c, d]
    )


def scores(cache, archive):
    models = frozen(archive)
    gs = {v: Grid(cache, v) for v in ["K", "P", "C", "L", "Kt", "Pt", "Lt"]}
    bad = sysinfo(cache)[1]
    log = []
    res = []
    comp = []
    series = {}
    paired = []
    table = []
    for k, q, arm in [
        ("K", "P", "unified"),
        ("K", "L", "legacy"),
        ("Kt", "Pt", "tickers"),
        ("Kt", "Lt", "legacy_tickers"),
    ]:
        s, p = gs[k], gs[q]
        a, b = s.at(), p.at()
        aa, bb = s.at(-250), p.at(-250)
        sf, pf = flows(cache, "K"), flows(cache, q[0])
        l = Ledger(arm, sec >= 0, log)
        l.add("five second uninterrupted history", sec >= 5)
        l.add("past scheduler and clock", clear(bad, T - 5 * NS, T))
        for g, z in [(s, a), (p, b)]:
            l.add(g.feed + " session", clear(g.breaks, T - 5 * NS, T))
            l.add(g.feed + " eligible quote", z["good"] & (z["age"] <= 5000))
            l.add(g.feed + " live trade window", clear(g.trade_gaps, T - 5 * NS, T))
        ready = l.m.copy()
        X = x6(a, b, sf, pf)
        fresh = (
            a["good"]
            & b["good"]
            & aa["good"]
            & bb["good"]
            & (aa["age"] <= 5000)
            & (bb["age"] <= 5000)
        )

        def change(g):
            return g.field("bbo_changed") != g.field("bbo_changed", -250)

        def moved(g):
            return np.logical_or.reduce(
                [
                    g.field(key) != g.field(key, -250)
                    for key in ("bid_px", "bid_qty", "ask_px", "ask_qty")
                ]
            )

        for h in [5, 30]:
            # Use common spot book targets even when inputs are tickers.
            target = gs["K"]
            y = target.ret(h * 1000)
            end = T + h * NS
            lab = Ledger(arm + str(h), ready, log)
            lab.add("target ends within sample", end < 36000 * NS)
            lab.add(
                "target book path",
                clear(target.breaks + target.stale, T, end)
                & target.at()["good"]
                & target.at(h * 1000)["good"],
            )
            lab.add("target scheduler", clear(bad, T, end))
            ok = lab.m
            preds = {alg: predict(models, h, X, alg) for alg in ("ridge", "tree")}
            for alg, r in preds.items():
                for subset, mask in [("all", ok), ("nonoverlap", ok & (sec % h == 0))]:
                    res.append(
                        dict(
                            arm=arm,
                            h=h,
                            alg=alg,
                            sample=subset,
                            **metrics(sec[mask], y[mask], r[mask])
                        )
                    )
            paired.append(
                dict(
                    arm=arm,
                    h=h,
                    **contrast(sec[ok], y[ok], preds["ridge"][ok], preds["tree"][ok])
                )
            )
            spot = predict(models, h, x6(a, bb, sf, pf), "ridge")
            perp = predict(models, h, x6(aa, b, sf, pf), "ridge")
            if h == 5:
                if arm == "unified":
                    series.update(frozen=preds["tree"], ready=ready, scoreable=ok, y=y)
                table.append((arm, ok & fresh, perp, spot, moved(s) & moved(p), preds))
            for subset, flag in [
                ("all", np.ones(len(T), bool)),
                ("both_changed", moved(s) & moved(p)),
                ("both_updated", change(s) & change(p)),
                ("spot_only", change(s) & ~change(p)),
                ("perp_only", ~change(s) & change(p)),
            ]:
                mask = ok & fresh & flag
                if mask.sum() > 10:
                    comp.append(
                        dict(
                            arm=arm,
                            h=h,
                            sample=subset,
                            **contrast(sec[mask], y[mask], perp[mask], spot[mask])
                        )
                    )
    common = np.logical_and.reduce([r[1] for r in table])
    for arm, ok, p, s, m, b in table:
        for alg, pr in b.items():
            res.append(
                dict(
                    arm=arm,
                    h=5,
                    alg=alg,
                    sample="matched",
                    **metrics(sec[common], series["y"][common], pr[common])
                )
            )
        comp.append(
            dict(
                arm=arm,
                h=5,
                sample="matched",
                **contrast(sec[common], series["y"][common], p[common], s[common])
            )
        )
    save("frozen", res)
    save("refresh", comp)
    save("frozen_pair", paired)
    save("frozen_filters", log)
    np.savez_compressed(cache / "frozen.npz", **series)


if __name__ == "__main__":
    scores(Path(sys.argv[1]), Path(sys.argv[2]))
