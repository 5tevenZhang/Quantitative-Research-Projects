"""Matched delay experiment. Only move a source cutoff earlier, never move a source message earlier."""

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.linear_model import LinearRegression

from audit import NS
from features import MAIN, dataset, model, screens, sec, split, subset
from grid import DELAY, MS, Grid, T, clear, sysinfo
from inference import Ledger, contrast, save


def pilot(cache, gs, bad):
    seconds = (
        int(
            json.loads((cache / "complete.json").read_text())["last"]
            - json.loads((cache / "complete.json").read_text())["origin"]
        )
        // NS
    )
    limits = [0, seconds * 6 // 10, seconds * 8 // 10, seconds]
    z = {}
    past = np.ones(len(T), bool)
    for s in "KPC":
        g = gs[s]
        for d in DELAY:
            a, b = g.at(-d), g.at(-d - 1000)
            past &= a["good"] & b["good"] & (a["age"] <= 1000) & (b["age"] <= 1000)
            z[s, d] = np.column_stack([1e4 * np.log(a["mid"] / b["mid"]), a["q"]])
    logs = []
    rows = []
    for target in "KPC":
        g = gs[target]
        for h in MAIN:
            y = g.ret(h, 250)
            u = T + (h + 250) * MS
            for strict in (False, True):
                kind = "strict" if strict else "endpoint"
                ledger = Ledger(f"{target}_{h}_{kind}", T >= 0, logs)
                limits_mask = np.zeros(len(T), bool)
                for a, b in zip(limits, limits[1:]):
                    limits_mask |= (sec >= a + 2) & (sec + h // 1000 < min(b, 35999))
                ledger.add("segment boundaries and purge", limits_mask)
                ledger.add("lag windows and clock steps", clear(bad, T - 1500 * MS, u))
                for s in "KPC":
                    grid = gs[s]
                    ledger.add(s + " sessions", clear(grid.breaks, T - 1500 * MS, T))
                    ledger.add(
                        s + " past freshness", clear(grid.quiet, T - 1500 * MS, T)
                    )
                ledger.add("all matched source cutoffs", past)
                ledger.add("target resets", clear(g.breaks, T, u))
                a, b = g.at(250), g.at(h + 250)
                ledger.add(
                    "target endpoints",
                    a["good"] & b["good"] & (a["age"] <= 1000) & (b["age"] <= 1000),
                )
                if strict:
                    ledger.add("target interior quiet periods", clear(g.quiet, T, u))
                ok = ledger.m
                tr = ok & (sec < limits[1])
                val = ok & (sec >= limits[1]) & (sec < limits[2])
                te = ok & (sec >= limits[2])

                def ols(x):
                    return LinearRegression().fit(x[tr], y[tr]).predict(x)

                base = ols(z[target, 0])
                for source in "KPC":
                    if source == target:
                        continue
                    for delay in DELAY:
                        pred = ols(np.column_stack([z[target, 0], z[source, delay]]))
                        rows.append(
                            dict(
                                target=target,
                                source=source,
                                h=h,
                                rule=kind,
                                ms=delay,
                                train=tr.sum(),
                                validation=val.sum(),
                                val_gain=100
                                * (
                                    1
                                    - np.sum((y[val] - pred[val]) ** 2)
                                    / np.sum((y[val] - base[val]) ** 2)
                                ),
                                **contrast(sec[te], y[te], base[te], pred[te]),
                            )
                        )
    save("pilot_delay", rows)
    save("pilot_filter_counts", logs)


def rich(cache, gs, bad):
    # Match each dose to every other dose, including zero. Endpoint and strict repeated separately.
    rows = []
    logs = []
    mk = "KPC"
    base_x, groups = dataset(gs, mk)
    for source in mk:
        common = np.ones(len(T), bool)
        for v in mk:
            for d in DELAY:
                a = gs[v].at(-d)
                common &= a["good"] & (a["age"] <= 1000)
            common &= clear(gs[v].stale, T - 10500 * MS, T)
        masks = {}
        for target in mk:
            if source == target:
                continue
            for h in MAIN:
                y = gs[target].ret(h)
                for strict in (False, True):
                    ok = screens(
                        gs,
                        bad,
                        mk,
                        target,
                        h,
                        logs,
                        f"{target}_{h}_{strict}_{source}",
                        strict=strict,
                    )
                    logs.append(
                        dict(
                            experiment=f"{target}_{h}_{strict}_{source}",
                            step="all doses matched",
                            before=ok.sum(),
                            removed=(ok & ~common).sum(),
                            remaining=(ok & common).sum(),
                        )
                    )
                    tr, te = split(ok & common, h)
                    x = base_x[
                        subset(base_x, groups, mk.replace(source, ""))
                    ].to_numpy()
                    p = model("ridge").fit(x[tr], y[tr]).predict(x[te])
                    masks[target, h, strict] = tr, te, y, p
        for d in DELAY:
            x = dataset(gs, mk, {source: d})[0].to_numpy() if d else base_x.to_numpy()
            for (target, h, strict), (tr, te, y, p) in masks.items():
                q = model("ridge").fit(x[tr], y[tr]).predict(x[te])
                rows.append(
                    dict(
                        target=target,
                        source=source,
                        h=h,
                        rule="strict" if strict else "endpoint",
                        ms=d,
                        train=tr.sum(),
                        **contrast(sec[te], y[te], p, q),
                    )
                )
            print(source, d, flush=True)
    save("conditional_delay", rows)
    save("delay_filters", logs)


def legacy(gs, bad):
    rows = []
    logs = []
    # Replace P by L, including its own trades. Keep P as the common target label.
    x, g = dataset(gs, "KPC")
    alt, ag = dataset(gs, "KLC")
    for target in "KPC":
        for h in MAIN:
            ok = screens(gs, bad, "KPCL", target, h, logs, target + str(h))
            tr, te = split(ok, h)
            y = gs[target].ret(h)
            for feed, xx, groups in [("P", x, g), ("L", alt, ag)]:

                def score(markets):
                    a = xx[subset(xx, groups, markets)].to_numpy()
                    return model("ridge").fit(a[tr], y[tr]).predict(a[te])

                full = score("K" + feed + "C")
                for source in "KPC":
                    if source == target:
                        continue
                    m = "KPC".replace(source, "").replace("P", feed)
                    rows.append(
                        dict(
                            target=target,
                            source=source,
                            h=h,
                            interface=feed,
                            **contrast(sec[te], y[te], score(m), full),
                        )
                    )
    save("legacy", rows)
    save("legacy_filters", logs)


if __name__ == "__main__":
    cache = Path(sys.argv[1])
    gs = {v: Grid(cache, v) for v in "KPCL"}
    bad = sysinfo(cache)[1]
    pilot(cache, gs, bad)
    legacy(gs, bad)
    rich(cache, gs, bad)
