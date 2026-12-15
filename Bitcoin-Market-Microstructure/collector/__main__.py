import argparse
import asyncio
import json
import math
import sys
import tempfile
from pathlib import Path

from .feeds import VENUES
from .report import format_report, report
from .storage import BatchWriter, ParquetStore, atomic_write, capture_lock


def positive(value):
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("supply a finite value greater than zero")
    return value


def verify_parts(root, states):
    """Reopen the data pages of the short preflight, including all four schemas."""
    import pyarrow.parquet as pq
    for feed in states:
        rows = 0
        for path in (root / feed.stream / f"venue={feed.venue}").rglob("*.parquet"):
            table = pq.ParquetFile(path).read()
            table.validate(full=True)
            if table.column("ts_local").null_count:
                raise ValueError(f"{feed.name} has a missing local receive time")
            rows += table.num_rows
        if rows == 0 or rows != states[feed].accepted:
            raise ValueError(f"{feed.name}: accepted {states[feed].accepted}, read back {rows}")
        print(f"PASS  {feed.name:<24} {rows:,} rows written and read back")


def mark_source(root, venue):
    marker = root / "source.json"
    if marker.exists():
        prior = json.loads(marker.read_text(encoding="utf-8")).get("venue")
        if prior != venue:
            raise ValueError(f"{root} contains {prior} data. Use a separate output directory for {venue}.")
    else:
        value = json.dumps({"venue": venue, "schema_version": 1}).encode("utf-8")
        atomic_write(marker, lambda handle: handle.write(value))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m collector", description="Bitcoin live market data")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="verify all four live streams and the Parquet round trip")
    check.add_argument("--venue", choices=VENUES, default="kraken")
    check.add_argument("--timeout", type=positive, default=45, metavar="SECONDS")
    record = sub.add_parser("record", help="capture until interrupted or the requested hours elapse")
    record.add_argument("--venue", choices=VENUES, default="kraken")
    record.add_argument("--out", type=Path, default=Path("data"))
    record.add_argument("--hours", type=positive, help="wall-clock duration, default runs until stopped")
    record.add_argument("--flush-seconds", type=positive, default=60, metavar="SECONDS")
    stats = sub.add_parser("report", help="read capture health and coverage from sealed parts")
    stats.add_argument("--out", type=Path, default=Path("data"))
    stats.add_argument("--json", action="store_true", help="include all gap endpoints as UTC epoch microseconds")
    args = parser.parse_args(argv)
    try:
        if args.command != "report":
            from .live import Journal, capture
        if args.command == "report":
            result = report(args.out)
            print(json.dumps(result, indent=2) if args.json else format_report(result))
        elif args.command == "check":
            with tempfile.TemporaryDirectory(prefix="btc-check-") as tmp:
                root = Path(tmp)
                store = ParquetStore(root)
                with Journal(root) as log:
                    states = asyncio.run(capture(BatchWriter(store.commit), log, feeds=VENUES[args.venue],
                                                 seconds=args.timeout, check=True))
                verify_parts(root, states)
        else:
            store = ParquetStore(args.out)
            seconds = args.hours * 3600 if args.hours else None
            with capture_lock(args.out):
                mark_source(args.out, args.venue)
                with Journal(args.out) as log:
                    asyncio.run(capture(BatchWriter(store.commit, args.flush_seconds), log,
                                        feeds=VENUES[args.venue], seconds=seconds))
        return 0
    except ModuleNotFoundError as exc:
        print(f"Missing dependency {exc.name}. Run: python -m pip install -r collector/requirements.txt", file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Collector error: {exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
