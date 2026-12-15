"""Build all numerical tables and plots directly from the capture."""

from pathlib import Path
import argparse
from capture import ingest, build
from execution_simulator import evaluate, ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache")
    args = parser.parse_args()
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    info = ingest(args.recording, args.cache)
    d, book, trades = build(args.cache, info, out)
    evaluate(d, book, trades, info["end_us"], out)
    from charts import render

    render()


if __name__ == "__main__":
    main()
