"""Run from this directory with Python 3.11 or later."""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys

from recorder.live import record
from recorder.storage import new_run, resolve, verify


def positive(s):
    v = float(s)
    if not math.isfinite(v) or v <= 0:
        raise argparse.ArgumentTypeError("Use a finite positive number")
    return v


def parser():
    p = argparse.ArgumentParser(description="BTC/USD public Level 2, ticker and trade recorder")
    commands = p.add_subparsers(required=True, dest="command")
    for mode in ("check", "record"):
        sub = commands.add_parser(
            mode,
            help="Test live subscriptions and storage" if mode == "check" else "Start a new recording",
        )
        sub.add_argument(
            "--out",
            type=Path,
            default=Path("checks" if mode == "check" else "captures"),
            help="Parent folder. Always creates an independent run.",
        )
        default = "both" if datetime.now(timezone.utc).date().isoformat() < "2027-03-01" else "unified"
        sub.add_argument(
            "--perp",
            choices=("both", "unified", "legacy"),
            default=default,
            help="Kraken perpetual interface. Default both until 2027-03-01, then unified.",
        )
        sub.add_argument("--depth", choices=(10, 25, 100), type=int, default=25)
        sub.add_argument("--raw", action="store_true", help="Include original accepted market frames")
        sub.add_argument("--no-ntp", action="store_true", help="Only use Kraken clock probes")
        sub.add_argument(
            "--min-free-gb",
            type=positive,
            default=0.25 if mode == "check" else 2,
            help="Stop when free space is below this reserve in decimal GB",
        )
        sub.add_argument("--flush-seconds", type=positive, default=15 if mode == "check" else 30)
        if mode == "check":
            sub.add_argument("--seconds", type=positive, default=90)
        else:
            length = sub.add_mutually_exclusive_group()
            length.add_argument("--hours", type=positive, help="Leave out to run until Ctrl+C")
            length.add_argument("--seconds", type=positive)
    for mode in ("report", "verify"):
        sub = commands.add_parser(
            mode, help="Show recent health" if mode == "report" else "Audit saved Parquet parts"
        )
        sub.add_argument(
            "--out", type=Path, default=Path("captures"), help="A run or parent (uses newest run)"
        )
        if mode == "verify":
            sub.add_argument(
                "--rebuild", action="store_true", help="Also regenerate reports after a closed run"
            )
        else:
            sub.add_argument("--json", action="store_true", help="Print JSON for the most recent day")
    return p


def status(root, as_json=False):
    reports = sorted((root / "reports").glob("*.json"))
    if not reports:
        raise ValueError("No sealed report yet. Wait for the first flush.")
    report = reports[-1]
    d = json.loads(report.read_text())
    if as_json:
        print(json.dumps(d, indent=2))
        return
    print(f"Report      {report.with_suffix('.html').resolve()}")
    print(f"{d['status']}  {d['phase']}  {d['start']} to {d['last']}  {d['market_rows']:,} market rows")
    for k, s in d["streams"].items():
        print(
            f"  {k:<29}  {s['rows']:>11,} rows   {s['updates']:>11,} live    max silence {s['max_silence_s']:.2f}s"
        )
    for a in d["alerts"]:
        print("  REVIEW   " + a)


def check_summary(meta, seconds):
    active = sum(count > 0 for count in meta["live_updates"].values())
    total = meta["expected_streams"]
    gaps = meta["issues"].get("sequence_gap", 0)
    print(f"Streams     {active}/{total} with live updates  |  sequence gaps {gaps}")
    print(f"Coinbase    {meta['coinbase_messages']:,} sequenced messages  |  "
          f"book updates {meta['live_updates'].get('coinbase_spot.book', 0):,}  |  "
          f"trades {meta['live_updates'].get('coinbase_spot.trade', 0):,}")
    clock = meta.get("final_check_clock") or {}
    sample = clock.get("sample")
    if sample:
        print(f"Clock       {clock['quality']}  |  {sample['source']}  |  "
              f"offset {sample['offset_us']/1000:+.1f} ms  |  round trip {sample['rtt_us']/1000:.1f} ms")
        if sample['rtt_us'] > 100_000:
            print("  REVIEW   Round trip exceeds 100 ms. Asymmetric network delay can bias the estimate.")
    else:
        print(f"Clock       {clock.get('quality', 'unverified')}")
    if active == total and total > 0 and not meta["issues"] and not meta["checks_failed"]:
        rate = meta["parquet_bytes"] * 86400 / max(seconds, 1) / 1e9
        print(f"Short-run storage estimate: {rate:.2f} GB/day, {3*rate:.2f} GB/72h, "
              f"{7*rate:.2f} GB/week. Allow extra space for busy markets.")
    else:
        print("Storage     Estimate withheld because this check had issues or incomplete data.")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "report":
            status(resolve(args.out), args.json)
        elif args.command == "verify":
            root = resolve(args.out)
            print(f"Verifying {root.resolve()}")
            result = verify(root, args.rebuild)
            print(json.dumps(result, indent=2))
            if result["phase"] == "running":
                print("Only sealed parts were checked. There is no clean shutdown marker.")
                return 2
            print("Integrity check passed for the listed parts.")
        else:
            seconds = args.seconds
            if getattr(args, "hours", None):
                seconds = args.hours * 3600
            root = new_run(args.out, args.command)
            meta = record(args, root, seconds)
            status(root)
            if args.command == "check":
                result = verify(root)
                print(
                    f"Read back {result['sealed_rows']:,} rows from {result['parts']} verified Parquet parts."
                )
                check_summary(meta, seconds)
            if meta["checks_failed"]:
                for msg in meta["checks_failed"]:
                    print("  FAIL     " + msg)
                print("See README.md for quiet trades, clock warnings and --perp options.")
                return 2
            if args.command == "check":
                print("PASS  Live updates, snapshots, depth, clock reference and Parquet readback.")
        return 0
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
