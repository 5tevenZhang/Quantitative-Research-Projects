"""Additional offline CRC32 check for stored top ten Kraken levels. No raw wire replay."""

import hashlib
import sys
import zipfile

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from numba import njit

from extract import LEVELS
from integrity import OUT


def crc_table():
    out = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
        out.append(c)
    return np.asarray(out, dtype=np.int64)


@njit(cache=True)
def check(ap, aq, bp, bq, crc, ps, qs, lut):
    bad = 0
    scale = 0
    for i in range(len(crc)):
        x = 4294967295
        for j in range(40):
            k = (j // 2) % 10
            if j < 20:
                v = ap[i, k] * ps if j % 2 == 0 else aq[i, k] * qs
            else:
                v = bp[i, k] * ps if j % 2 == 0 else bq[i, k] * qs
            m = int(round(v))
            if abs(v - m) > 0.00005:
                scale += 1
            w = 1
            while w * 10 <= m:
                w *= 10
            while w > 0:
                c = m // w
                x = lut[(x ^ (48 + c)) & 255] ^ (x >> 8)
                m -= c * w
                w //= 10
        if (x ^ 4294967295) != crc[i]:
            bad += 1
    return bad, scale


def run(paths):
    inv = pd.read_csv(OUT / "inventory.csv")
    zips = [zipfile.ZipFile(p) for p in paths]
    rows = []
    lut = crc_table()
    for r in inv.itertuples():
        raw = zips[r.archive - 1].read(r.path)
        assert hashlib.sha256(raw).hexdigest() == r.sha256
        t = pq.ParquetFile(pa.BufferReader(raw)).read(
            columns=["venue", "checksum"] + LEVELS, use_threads=False
        )
        for v, ps, qs in [("kraken_spot", 10, 10**8), ("kraken_perp", 1, 10**4)]:
            d = t.filter(pc.and_(pc.equal(t["venue"], v), pc.is_valid(t["checksum"])))
            if not len(d):
                continue
            bp, bq, ap, aq = [
                pc.list_flatten(d[k]).to_numpy().reshape(-1, 25) for k in LEVELS
            ]
            err, scale = check(ap, aq, bp, bq, d["checksum"].to_numpy(), ps, qs, lut)
            rows.append([r.part, v, len(d), err, scale])
        if r.part % 750 == 0:
            print(r.part, flush=True)
    d = pd.DataFrame(
        rows, columns="part venue checked mismatches scale_violations".split()
    )
    print(d.groupby("venue").sum())
    d.to_csv(OUT / "checksum.csv", index=False)


if __name__ == "__main__":
    run(sys.argv[1:3])
