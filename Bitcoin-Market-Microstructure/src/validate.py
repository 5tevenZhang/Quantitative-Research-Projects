"""Check the aggregate interface, relative links and selected numerical identities."""

import re
from argparse import ArgumentParser
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def compare(folder):
    published = ROOT / "results"
    target = {
        p.relative_to(published)
        for p in published.glob("*/*.csv")
        if p.parent.name != "kraken"
    }
    found = {p.relative_to(folder) for p in folder.glob("*/*.csv")}
    if target != found:
        raise ValueError(f"Missing {target-found}, extra {found-target}")
    ident = 0
    for key in sorted(target):
        a, b = published / key, folder / key
        if a.read_bytes() == b.read_bytes():
            ident += 1
        else:
            pd.testing.assert_frame_equal(
                pd.read_csv(a),
                pd.read_csv(b),
                check_dtype=False,
                check_exact=False,
                rtol=1e-7,
                atol=1e-9,
            )
    print(len(target), "replay tables matched,", ident, "byte-identical")


def links():
    n = 0
    for p in ROOT.rglob("*.md"):
        if any(i.startswith(".") for i in p.relative_to(ROOT).parts):
            continue
        for s in re.findall(r"\]\(([^)]+)\)", p.read_text(encoding="utf-8")):
            if s.startswith(("https://", "http://", "#")):
                continue
            dest = (p.parent / s.split("#")[0]).resolve()
            if not dest.is_relative_to(ROOT) or not dest.exists():
                raise ValueError((p, s))
            n += 1
    print(n, "relative documentation links verified")


def claims():
    def check(table, expr, col, expected, decimals):
        d = pd.read_csv(ROOT / "results" / (table + ".csv")).query(expr)
        if len(d) != 1:
            raise ValueError((table, expr, len(d)))
        np.testing.assert_allclose(
            d[col].iloc[0], expected, rtol=0, atol=0.50001 * 10 ** (-decimals)
        )

    sums = [
        (
            "forecasting/pooled_scores",
            "arm=='Pt' and h==5 and model=='tree' and period=='pooled' and sample=='all'",
            dict(r2=(0.0268, 4), ic=(0.1822, 4), n=(93023, 0)),
        ),
        (
            "forecasting/pooled_scores",
            "arm=='Pt' and h==30 and model=='ridge' and period=='pooled' and sample=='all'",
            dict(r2=(0.0033, 4), n=(88816, 0)),
        ),
        (
            "forecasting/scores",
            "model=='gbt' and target=='K' and h==5000 and sample=='all'",
            dict(n=(6186, 0), r2=(0.2119, 4), ic=(0.461, 3), nonzero=(2618, 0)),
        ),
        (
            "forecasting/contrasts",
            "target=='K' and h==5000 and family=='depth' and expanded=='K_depth'",
            dict(gain_pct=(6.51, 2)),
        ),
        (
            "forecasting/contrasts",
            "target=='K' and h==5000 and family=='depth' and expanded=='KPC_depth'",
            dict(gain_pct=(0.20, 2)),
        ),
        (
            "signal_decay/extended_half",
            "series=='frozen' and subset=='strong'",
            dict(n=(1151, 0), half_ms=(2058, 0), lo=(1331, 0), hi=(3570, 0)),
        ),
        (
            "execution/saving",
            "period=='whole' and size==.001 and fee==5 and ms==100 and base=='twap' and alternative=='frozen'",
            dict(common=(6980, 0), saving_bp=(0.102, 3), lo=(0.075, 3), hi=(0.128, 3)),
        ),
        (
            "execution/markout",
            "period=='whole' and model=='frozen' and ms==100",
            dict(n=(38971, 0), gap=(-0.952, 3), lo=(-1.463, 3), hi=(-0.476, 3)),
        ),
        (
            "execution/directional",
            "period=='whole' and size==.001 and fee==5 and ms==100 and rule=='strong'",
            dict(
                trades=(119, 0),
                net_usd=(-5.22, 2),
                gross_usd=(0.32, 2),
                break_even=(0.289, 3),
            ),
        ),
        (
            "execution/saving",
            "period=='test' and size==.001 and fee==5 and ms==100 and base=='KP' and alternative=='KPC'",
            dict(common=(1236, 0), saving_bp=(0.011, 3)),
        ),
    ]
    for v, n, delay, gain, after in [
        ("K", 6186, 131, 2.62, 0.49),
        ("P", 6271, 193, 3.83, 0.98),
    ]:
        sums.append(
            (
                "cross_exchange/families",
                f"family=='conditional' and source=='C' and target=='{v}' and level=='depth' and h==5000",
                dict(
                    n=(n, 0),
                    positive_blocks=(8, 0),
                    gain_pct=(gain, 2),
                    p_holm=(0.09375, 5),
                ),
            )
        )
        sums.append(
            (
                "cross_exchange/conditional_delay",
                f"rule=='endpoint' and source=='C' and target=='{v}' and h==5000 and ms=={delay}",
                dict(n=(n, 0), gain_pct=(after, 2)),
            )
        )
    for table, expr, fields in sums:
        for key, (expected, decimals) in fields.items():
            check(table, expr, key, expected, decimals)
    print(sum(len(row[2]) for row in sums), "headline quantities reconciled")


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--compare", type=Path)
    flags = cli.parse_args()
    links()
    claims()
    if flags.compare:
        compare(flags.compare)
