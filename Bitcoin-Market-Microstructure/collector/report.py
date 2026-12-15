"""Data-quality report from sealed Parquet footers and the capture journals."""

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone

from .feeds import FEEDS, GAP_US, VENUES
from .storage import META_KEY


def merge(intervals, slack=0):
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1] + slack:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([start, end])
    return result


def intersect(left, right):
    out = []
    i = j = 0
    while i < len(left) and j < len(right):
        start = max(left[i][0], right[j][0])
        end = min(left[i][1], right[j][1])
        if start <= end:
            out.append([start, end])
        if left[i][1] <= right[j][1]:
            i += 1
        else:
            j += 1
    return out


def holes(intervals, start, end):
    result = []
    cursor = start
    for a, b in intervals:
        if a > cursor:
            result.append([cursor, a])
        cursor = max(cursor, b)
    if cursor < end:
        result.append([cursor, end])
    return result


def utc(value):
    if value is None:
        return None
    return datetime.fromtimestamp(value / 1e6, timezone.utc).isoformat(timespec="milliseconds")


def load_journals(root):
    bounds = []
    rejected, retries = Counter(), Counter()
    runs = Counter()
    for path in sorted((root / "logs").glob("run-*.jsonl")):
        state = "open_or_unclean"
        latest = Counter()
        with path.open(encoding="utf-8") as file:
            for line in file:
                if not line.endswith("\n"):
                    break  # A hard kill or a concurrent writer can leave a partial tail.
                event = json.loads(line)
                kind = event["event"]
                bounds.append(event.get("capture_end_us", event["ts"]))
                if kind == "run_end":
                    state = event["status"]
                if kind == "retry":
                    retries[event["feed"]] += 1
                if kind == "bad_frame":
                    latest[event["feed"]] = max(latest[event["feed"]], event["total"])
                for key, values in event.get("feeds", {}).items():
                    latest[key] = max(latest[key], values["rejected"])
        runs[state] += 1
        rejected.update(latest)
    return bounds, retries, rejected, dict(runs)


def read_parts(root, feeds):
    import pyarrow.parquet as pq
    for feed in feeds:
        base = root / feed.stream / f"venue={feed.venue}" / f"symbol={feed.partition_symbol}"
        for path in base.glob("date=*/hour=*/part-*.parquet"):
            footer = pq.read_metadata(path)
            metadata = footer.metadata or {}
            if META_KEY not in metadata:
                raise ValueError(f"capture quality metadata is missing in {path}")
            yield feed.name, footer.num_rows, path.stat().st_size, json.loads(metadata[META_KEY])


def summarize(parts, journals, feeds=FEEDS):
    bounds, retries, rejected, runs = journals
    endpoints = list(bounds)
    streams = {}
    by_session = defaultdict(lambda: defaultdict(list))
    for feed in feeds:
        streams[feed.name] = {"rows": 0, "bytes": 0, "parts": 0, "flags": Counter(),
                              "skipped_agg_ids": 0, "retries": retries[feed.name],
                              "rejected_frames": rejected[feed.name]}
    for name, rows, size, info in parts:
        s = streams[name]
        s["rows"] += rows
        s["bytes"] += size
        s["parts"] += 1
        s["flags"].update(info["flags"])
        s["skipped_agg_ids"] += info["skipped_agg_ids"]
        for session, start, end in info["spans"]:
            by_session[name][session].append((start, end))
            endpoints.extend((start, end))
    if not endpoints:
        raise ValueError("no capture journals or sealed Parquet parts in this directory")
    start, end = min(endpoints), max(endpoints)
    duration = (end - start) / 1e6
    common = [[start, end]]
    for name, s in streams.items():
        # Bridge consecutive parts only inside the same live socket and within the silence limit.
        intervals = merge(interval for spans in by_session[name].values()
                          for interval in merge(spans, GAP_US))
        gaps = holes(intervals, start, end)
        covered_s = sum(b - a for a, b in intervals) / 1e6
        gap_s = [(b - a) / 1e6 for a, b in gaps]
        s.update(first_utc=utc(intervals[0][0]) if intervals else None,
                 last_utc=utc(intervals[-1][1]) if intervals else None,
                 rows_per_second=s["rows"] / duration if duration else None,
                 observed_coverage_pct=100 * covered_s / duration if duration else None,
                 gap_count=len(gaps), total_gap_s=sum(gap_s), longest_gap_s=max(gap_s, default=0),
                 gaps_us=gaps, sessions_with_rows=len(by_session[name]))
        common = intersect(common, intervals)
    return {"start_utc": utc(start), "end_utc": utc(end), "window_hours": duration / 3600,
            "all_four_observed_hours": sum(b - a for a, b in common) / 3_600_000_000,
            "longest_all_four_interval_hours": max((b - a for a, b in common), default=0) / 3_600_000_000,
            "silence_limit_s": GAP_US / 1e6, "runs": runs, "streams": streams}


def report(root):
    marker = root / "source.json"
    if not marker.is_file():
        raise ValueError(f"no source.json in {root}. Supply the capture directory used by record.")
    source = json.loads(marker.read_text(encoding="utf-8"))["venue"]
    feeds = VENUES[source]
    return {"venue": source, **summarize(read_parts(root, feeds), load_journals(root), feeds)}


def format_report(result):
    lines = [f"UTC window   {result['start_utc']} to {result['end_utc']}",
             f"Window       {result['window_hours']:.4f} h",
             f"All four feeds observed together   {result['all_four_observed_hours']:.4f} h",
             f"Longest uninterrupted overlap      {result['longest_all_four_interval_hours']:.4f} h",
             f"Runs         {result['runs']}", "",
             f"{'Feed':<25} {'Rows':>12} {'MiB':>9} {'Rows/s':>9} {'Coverage':>9} "
             f"{'Gaps':>6} {'Gap s':>10} {'Max gap s':>10} {'Retries':>8} {'Rejected':>9}"]
    for name, s in result["streams"].items():
        coverage = s["observed_coverage_pct"]
        pct = "n/a" if coverage is None else f"{coverage:.3f}%"
        rate = "n/a" if s["rows_per_second"] is None else f"{s['rows_per_second']:.2f}"
        lines.append(f"{name:<25} {s['rows']:>12,} {s['bytes']/2**20:>9.2f} {rate:>9} "
                     f"{pct:>9} {s['gap_count']:>6} {s['total_gap_s']:>10.2f} "
                     f"{s['longest_gap_s']:>10.2f} {s['retries']:>8} {s['rejected_frames']:>9}")
    for name, s in result["streams"].items():
        lines.append(f"{name}   flags={dict(s['flags'])}   skipped_agg_ids={s['skipped_agg_ids']}")
    return "\n".join(lines)
