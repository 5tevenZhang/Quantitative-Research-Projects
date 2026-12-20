"""Verify ordered capture bytes and construct the Parquet inventory."""

import hashlib
import os
import re
import sys
import zipfile
from pathlib import Path

import pandas as pd

OUT = Path(os.environ.get("BTC_TABLES", "private/tables")).resolve()


def verify(paths):
    entries = []
    archives = []
    OUT.mkdir(exist_ok=True, parents=True)
    for k, p in enumerate(paths, 1):
        with p.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        with zipfile.ZipFile(p) as z:
            for info in z.filelist:
                if info.is_dir():
                    continue
                m = re.fullmatch(r"hour=(\d\d)/part-(\d{9})\.parquet", info.filename)
                if not m:
                    raise ValueError(info.filename)
                payload = z.read(info)
                assert len(payload) == info.file_size
                entries.append(
                    [
                        k,
                        int(m[2]),
                        m[1],
                        info.filename,
                        len(payload),
                        f"{info.CRC:08x}",
                        hashlib.sha256(payload).hexdigest(),
                    ]
                )
        archives.append([k, p.stat().st_size, digest])
    d = pd.DataFrame(
        entries, columns=["archive", "part", "hour", "path", "bytes", "crc32", "sha256"]
    ).sort_values("part")
    assert list(d.part) == list(range(1, 4530)) and d.sha256.is_unique
    d.to_csv(OUT / "inventory.csv", index=False)
    print(d.groupby("archive").agg({"part": ["min", "max", "size"], "bytes": "sum"}))
    a = pd.DataFrame(archives, columns=["archive", "bytes", "sha256"])
    a.to_csv(OUT / "archives.csv", index=False)
    print(a.to_string(index=False))


if __name__ == "__main__":
    verify([Path(p) for p in sys.argv[1:]])
