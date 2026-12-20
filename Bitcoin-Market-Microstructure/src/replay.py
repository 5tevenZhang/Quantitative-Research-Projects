"""Resumable replication of the two fixed recordings. Offline only."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def digest(p):
    with p.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for s in ("part1", "part2", "original", "frozen", "cache"):
        cli.add_argument("--" + s, type=Path, required=True)
    cli.add_argument("--resume", action="store_true")
    args = cli.parse_args()
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Validation needs assertions enabled")
    a, b, raw, m, c = [
        v.resolve()
        for v in (args.part1, args.part2, args.original, args.frozen, args.cache)
    ]
    c.mkdir(parents=True, exist_ok=True)
    progress = c / "stages.json"
    if any(c.iterdir()) and (not args.resume or not progress.is_file()):
        raise RuntimeError(
            "Use an empty work directory or --resume with its stage ledger."
        )
    identity = [digest(p) for p in (a, b, raw, m)]
    scripts = [
        p
        for p in sorted(HERE.glob("*.py"))
        if p.stem
        not in {
            "charts",
            "report",
            "notebooks",
            "demo",
            "sessions",
            "export",
            "validate",
        }
    ]
    key = [
        identity,
        {p.name: digest(p) for p in scripts + [HERE / "forecast_digest.json"]},
    ]
    state = (
        json.loads(progress.read_text())
        if progress.exists()
        else {"identity": key, "done": []}
    )
    if state["identity"] != key:
        raise ValueError(
            "Inputs or calculation code changed. Start with a fresh cache."
        )

    def checkpoint():
        tmp = c / "stages.tmp"
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(progress)

    checkpoint()
    table = c / "tables"
    table.mkdir(exist_ok=True)
    k = c / "depth"
    old = c / "ticker"
    env = dict(
        os.environ,
        BTC_TABLES=str(table),
        **{v + "_NUM_THREADS": "1" for v in ("OPENBLAS", "OMP", "MKL", "NUMEXPR")},
    )
    stages = [
        ("integrity", a, b),
        ("pages", a, b),
        ("checksum", a, b),
        ("baseline", m, raw, old),
        ("extract", a, b, k),
        ("audit", k),
        ("pages", "--clocks", k),
        ("grid", k),
        ("transfer", k, m),
        ("pooling", k, old, m, raw),
        *(("train", k, v) for v in "KPC"),
        ("regimes", k),
        ("latency", k),
        ("stress", k, m),
        ("decay", k),
        ("diagnostics", k),
        ("execution", k),
        ("selection", k),
        ("controls", k, m),
        ("summaries", k),
        ("export", table, c / "aggregates"),
    ]
    for i, (module, *params) in enumerate(stages):
        stage = f"{i+1:02d}_{module}"
        if stage in state["done"] and module != "export":
            continue
        print(stage, flush=True)
        subprocess.run(
            [sys.executable, "-u", str(HERE / (module + ".py")), *map(str, params)],
            env=env,
            check=True,
        )
        if stage not in state["done"]:
            state["done"].append(stage)
        checkpoint()
    print("Aggregate tables are in", c / "aggregates")


if __name__ == "__main__":
    main()
