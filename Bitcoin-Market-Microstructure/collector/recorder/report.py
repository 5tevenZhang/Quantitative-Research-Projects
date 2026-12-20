"""A self-contained local report. It makes no external requests."""

from html import escape


def fmt(n):
    if n is None:
        return "—"
    if isinstance(n, float):
        return f"{n:,.3f}".rstrip("0").rstrip(".")
    if isinstance(n, int):
        return f"{n:,}"
    return escape(str(n))


def pct(n):
    return "—" if n is None else f"{n:.1%}"


def table(head, rows):
    titles = "".join("<th>" + escape(v) + "</th>" for v in head)
    body = "".join("<tr>" + "".join("<td>" + fmt(v) + "</td>" for v in r) + "</tr>" for r in rows)
    return (
        f'<div class="scroll"><table><thead><tr>{titles}</tr></thead><tbody>{body}</tbody></table></div>'
    )


def render(d):
    streams = d["streams"]
    pairs = d["ticker_vs_book"]
    clock = d["clock"]
    color = {"OK": "#126b55", "MISSING": "#ab3224", "REVIEW": "#91500d"}[d["status"]]
    notes = "".join("<li>" + escape(x) + "</li>" for x in d["alerts"])
    rows = table(
        [
            "Market and stream",
            "Rows",
            "Frames/s",
            "Median ms",
            "P95 ms",
            "Longest silence, s",
            "Silences",
            "BBO changes",
            "Price changes",
        ],
        (
            (
                k,
                s["rows"],
                s["frames_per_s"],
                s["interarrival_p50_ms"],
                s["interarrival_p95_ms"],
                s["max_silence_s"],
                s["silences"],
                s["bbo_changes"] if not k.endswith(".trade") else None,
                s["price_changes"] if not k.endswith(".trade") else None,
            )
            for k, s in streams.items()
        ),
    )
    match = table(
        [
            "Market",
            "Ticker updates",
            "L2 BBO changes",
            "Ticker BBO changes",
            "L2 / ticker",
            "Same prices",
            "Same BBO",
            "Median L2 age, ms",
        ],
        (
            (
                k,
                s["ticker_updates"],
                s["l2_bbo_changes"],
                s["ticker_bbo_changes"],
                s["l2_to_ticker_bbo_ratio"],
                pct(s["price_agreement"]),
                pct(s["bbo_agreement"]),
                s["latest_l2_bbo_age_p50_ms"],
            )
            for k, s in pairs.items()
        ),
    )
    ahead = table(
        [
            "Market and stream",
            "Seconds active",
            "Sessions",
            "Exchange ahead of host",
            "Exchange ahead of estimate",
            "No estimate",
            "ID jumps",
        ],
        (
            (
                k,
                s["seconds_with_events"],
                s.get("sessions", 0),
                pct(s["raw_ahead_fraction"]),
                pct(s["adjusted_ahead_fraction"]),
                s.get("no_clock_estimate", 0),
                s.get("id_jump", 0),
            )
            for k, s in streams.items()
        ),
    )
    errors = table(
        ["Time in UTC", "Source", "Event", "Details"],
        ((i["time"], i["venue"], i["event"], i["detail"]) for i in d["first_40_incidents"]),
    )
    counts = " &nbsp; · &nbsp; ".join(
        f"{escape(k)} {fmt(v)}" for k, v in clock["rows_by_quality"].items()
    )
    cards = [
        ("Market rows", d["market_rows"]),
        ("Elapsed seconds", d["elapsed_s"]),
        ("Shared active seconds¹", d["primary_books_active_seconds"]),
        (
            "Max clock offset, ms",
            None if clock["max_abs_offset_us"] is None else clock["max_abs_offset_us"] / 1000,
        ),
    ]
    metrics = "".join(f"<div><small>{escape(k)}</small><b>{fmt(v)}</b></div>" for k, v in cards)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>BTC/USD · {d['start'][:10]} UTC</title>
<style>
*{{box-sizing:border-box}}body{{max-width:1320px;margin:auto;padding:28px 3%;background:#f3f6f8;
color:#162d42;font:15px/1.48 system-ui,sans-serif;font-variant-numeric:tabular-nums}}
header,section{{border-radius:12px;background:white;padding:20px 24px;margin-bottom:16px;border:1px solid #dde4e9}}
header{{background:#102e46;color:#fff}}h1{{margin:6px 0;font-size:clamp(22px,4vw,32px);line-height:1.2}}
h2{{font-size:19px;margin:0 0 12px}}p{{margin:10px 0 2px;color:#496276}}header p,small{{color:#bad6e2}}
strong{{padding:5px 11px;background:{color};color:#fff;border-radius:5px;margin-right:12px;font-size:13px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(168px,1fr));gap:16px;margin-top:20px}}
b{{display:block;font-size:23px}}.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:14px}}
th,td{{text-align:right;padding:9px 10px;border-bottom:1px solid #e2ebf0}}th{{font-size:12px;font-weight:600;
background:#e9f3f5;color:#275568}}td:first-child,th:first-child{{text-align:left;white-space:nowrap}}
tbody tr:hover{{background:#f3f9fc}}ul{{padding-left:20px}}footer{{overflow-wrap:anywhere;font-size:13px;color:#52647a}}
</style></head><body>
<header><small>BTC / USD &nbsp; · &nbsp; DATA QUALITY &nbsp; · &nbsp; {escape(d['phase'].upper())}</small>
<h1>{d['start'][:10]} UTC</h1><p>{d['start']} to {d['last']}</p><div class="cards">{metrics}</div></header>
<section><h2><strong>{d['status']}</strong>Capture checks</h2>
{('<ul>'+notes+'</ul>') if notes else 'All configured streams reported updates. No configured alert fired.'}
<p>¹ Seconds with at least one book message from Kraken spot, Kraken perpetual and Coinbase spot.
The unified perpetual feed is used when enabled. Quiet seconds alone do not establish packet loss.</p></section>
<section><h2>Book and ticker publication</h2>{match}
<p>Each live ticker is compared to the most recent book received on that connection. BBO includes sizes.
L2 age measures time since the last change in the best bid or offer. It cannot identify network latency.
Ratios exclude comparisons before both streams appeared. A dash means there was no denominator or observation.</p></section>
<section><h2>Activity and gaps</h2>{rows}
<p>Intervals use local monotonic receive times within a session. Silences include the start and end of the reporting window.
Thresholds are 5 seconds for books, 30 for tickers and 60 for trades.</p></section>
<section><h2>Timing and continuity</h2><p>{counts}</p>
<p>Largest detected clock step was {fmt(clock['max_step_us']/1000)} ms.
The largest change in offset from the same reference within a clock segment was {fmt(clock['max_offset_change_us']/1000)} ms.
Only rows with an exchange timestamp and the relevant clock are used for each fraction.</p>{ahead}</section>
<section><h2>First 40 incidents</h2>{errors if d["first_40_incidents"] else "No incidents recorded."}
<p>The event journal includes connection attempts and clock samples. Check the JSON report for all counts.</p></section>
<footer>Run {escape(d['run'])} &nbsp; · &nbsp; Sealed data only &nbsp; · &nbsp; Times in UTC</footer>
</body></html>"""
