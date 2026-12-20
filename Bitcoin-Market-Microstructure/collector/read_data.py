"""Stream one run in receipt order. Example: python read_data.py --venue kraken_perp"""

import argparse
import json
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.parquet as pq

from recorder.storage import resolve


def batches(run, venue=None, channel="book", columns=None):
    """Yield Arrow tables, one sealed part at a time. Run verify before analysis."""
    root = resolve(Path(run))
    with (root / "parts.jsonl").open(encoding="utf-8") as manifest:
        for line in manifest:
            file = root / json.loads(line)["file"]
            if not file.resolve().is_relative_to(root.resolve()) or file.suffix != ".parquet":
                raise ValueError("Unexpected manifest path")
            read = list(dict.fromkeys([*columns, "venue", "channel"])) if columns else None
            t = pq.ParquetFile(file).read(columns=read)
            if channel:
                t = t.filter(pc.equal(t["channel"], channel))
            if venue:
                t = t.filter(pc.equal(t["venue"], venue))
            if len(t):
                yield t.select(columns) if columns else t


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Preview the first records in receipt order")
    p.add_argument("--out", type=Path, default=Path("captures"))
    p.add_argument(
        "--venue", choices=("kraken_spot", "kraken_perp", "kraken_perp_legacy", "coinbase_spot")
    )
    p.add_argument("--channel", choices=("book", "ticker", "trade", "system"), default="book")
    p.add_argument("--rows", type=int, default=3)
    args = p.parse_args()
    left = args.rows
    if left <= 0:
        p.error("Provide a positive row count")
    for table in batches(args.out, args.venue, args.channel):
        for r in table.slice(0, left).to_pylist():
            print(json.dumps({k: v for k, v in r.items() if v is not None and k != "raw"}))
            left -= 1
        if left == 0:
            break
    if left == args.rows:
        print("No matching observations in this run.")
