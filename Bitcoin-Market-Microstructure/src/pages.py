"""Full page CRC and buffer validation, plus optional original recorder receipts."""

import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from audit import frames
from inference import save
from integrity import OUT


def check(paths):
    z = [zipfile.ZipFile(p) for p in paths]
    inv = pd.read_csv(OUT / "inventory.csv")
    rows = []
    counts = {}
    first = None
    for r in inv.itertuples():
        raw = z[r.archive - 1].read(r.path)
        if hashlib.sha256(raw).hexdigest() != r.sha256:
            raise ValueError("Part digest changed")
        t = pq.ParquetFile(pa.BufferReader(raw), page_checksum_verification=True).read(
            use_threads=False
        )
        t.validate(full=True)
        if first is None:
            first = t.schema
            (OUT / "schema.txt").write_text(str(first) + "\n", encoding="utf-8")
        assert first.equals(t.schema, check_metadata=True)
        for u in (
            t.select(["venue", "symbol", "channel"])
            .group_by(["venue", "symbol", "channel"], use_threads=False)
            .aggregate([([], "count_all")])
            .to_pylist()
        ):
            k = (u["venue"], u["symbol"], u["channel"])
            counts[k] = counts.get(k, 0) + u["count_all"]
        rows.append(
            dict(
                part=r.part,
                rows=len(t),
                full_validation=True,
                checksum_verification_enabled=True,
            )
        )
        if r.part % 750 == 0:
            print(r.part, flush=True)
    save("pages", rows)
    save(
        "symbols",
        [
            dict(venue=k[0], symbol=k[1], channel=k[2], rows=v)
            for k, v in counts.items()
        ],
    )


def verify(root):
    inv = (
        pd.read_csv(OUT / "inventory.csv")
        .merge(pd.read_csv(OUT / "parts.csv"), on="part")
        .sort_values("part")
    )
    s = pd.read_csv(OUT / "symbols.csv").query("channel!='system'")
    counts = {r.venue + "." + r.channel: r.rows for r in s.itertuples()}
    meta = json.loads((root / "run.json").read_text(encoding="utf-8"))
    entries = [
        json.loads(line)
        for line in (root / "parts.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len(entries) != len(inv):
        raise ValueError("Part count mismatch")
    for e, row in zip(entries, inv.to_dict("records")):
        if e["file"] != "data/date=" + pd.to_datetime(
            row["first_local_us"], unit="us"
        ).strftime("%Y-%m-%d") + "/" + row["path"] or any(
            e[k] != row[k] for k in ["bytes", "rows", "first", "last", "sha256"]
        ):
            raise ValueError(f"Mismatch at {row['part']}")
    if (
        meta["phase"] != "complete"
        or meta["parts"] != len(inv)
        or meta["sealed_rows"] != inv.rows.sum()
        or meta["market_rows"] != inv.market.sum()
        or meta["counts"] != counts
    ):
        raise ValueError("Session totals differ")
    print(
        "All recorder digests, boundaries and totals agree with the independent inventory."
    )


def checks(cache):
    out = []
    for v in "KPCL":
        a = pd.concat(frames(cache, v + "trade"), ignore_index=True)
        reverse = a.ts_exchange.diff() < 0
        tie = a.frame_id.diff() == 0
        out.append(
            dict(
                feed=v,
                records=len(a),
                reversals=reverse.sum(),
                within_frame=(reverse & tie).sum(),
                between_frame=(reverse & ~tie).sum(),
                between_frame_repeat=(reverse & ~tie & a.trade_uid.duplicated()).sum(),
                negative_ages=(a.ts_local < a.ts_exchange).sum(),
                duplicate_id=a.trade_uid.duplicated().sum(),
                worst_reverse_ms=max(0, -a.ts_exchange.diff().min()) / 1000,
            )
        )
    save("trade_clock", out)


if __name__ == "__main__":
    if sys.argv[1] == "--compare":
        verify(Path(sys.argv[2]))
    elif sys.argv[1] == "--clocks":
        checks(Path(sys.argv[2]))
    else:
        check(sys.argv[1:3])
