# Research guide

## Comparing the feeds

Use the reconstructed Level 2 best bid and ask on **both** sides of the spot–perpetual comparison. Keep each ticker as a diagnostic series. The ticker pair has different publication rules. A faster ticker can appear more informative even if the underlying markets respond at the same time.

1. Check the report for shared activity, connection gaps, clock steps, scheduler lag and rejected books. Restrict the main experiment to valid overlapping periods. Split at reconnects and clock steps. Avoid carrying a pre-gap quote through a disconnection.
2. Within each venue, compare book and ticker median and 95th percentile interarrival times. Separate price changes from price-or-size changes. The latter is called a BBO change here. Repeated updates to deeper levels alone do not count as changes to the BBO.
3. Use the daily ticker comparison to assess publication differences. When a live ticker arrives, the recorder compares it with the latest book already received on that socket. It excludes snapshots, missing book state and books more than five seconds old. The BBO ratio divides observed book BBO changes after the ticker appears by qualifying ticker BBO changes. A dash indicates no usable denominator. The age is measured since the current book BBO last changed. These are descriptive statistics of locally observed messages. They cannot separate exchange batching, network transit and application scheduling.
4. For the primary analysis, construct a common time grid using `recv_mono_ns` within one run. At each cutoff, use only the latest eligible book already received for each market. Repeat with an identical staleness limit and an identical sampling grid. Compare the same experiment with the ticker pair to quantify sensitivity. Do not combine the two perpetual interfaces into one time series.
5. Treat Coinbase spot as a separate third market. Its public market trades can group about 250 ms of activity in one frame. Preserve receipt time for feature availability. Exchange timestamps help diagnose timing but are unsafe as proof of when the recorder knew a price.

Displayed depth supports size-aware execution estimates and book imbalance. Aggregated L2 cannot establish queue position, hidden liquidity, the actual fill probability of a passive order or market impact.

## Files and order

Each run has a unique directory. A new run never appends to an old capture. The v2 schema uses a single ordered event table across markets. The original project used distinct quote and trade folders. Direct use of the original ZIP ingestion script requires adapting that script.

| Path | Contents |
| --- | --- |
| `run.json` | Interface choices, endpoints, requests, run phase, final row counts and faults |
| `heartbeat.json` | Latest committed counts, free bytes, disk usage and phase |
| `parts.jsonl` | Authoritative file order, row bounds, sizes and SHA-256 digests |
| `data/date=*/hour=*/part-*.parquet` | Zstandard-compressed event rows grouped by raw host UTC hour |
| `journal.jsonl` | System events including incident times, samples and reconnects |
| `reports/YYYY-MM-DD.html` | Local daily report with activity, comparison and incident tables |
| `reports/YYYY-MM-DD.json` | Machine-readable daily data and timing statistics |

Use the manifest order if the host clock steps backwards. Each file is written to a temporary path, flushed and renamed before the manifest is updated. Normal flushes occur at 8,192 rows or 30 seconds, with an early flush after about ten seconds. The writer has a bounded queue. An abrupt shutdown can lose the pending batch and queued writes. A clean checksum or file audit cannot prove uninterrupted upstream delivery.

## Data fields

| Fields | Meaning |
| --- | --- |
| `recv_seq`, `frame_id`, `session_id` | Global row order within a run, accepted market message number, unique connection ID. Trades in one frame share a receive timestamp and frame number. |
| `venue`, `symbol`, `channel`, `snapshot` | Market identity, wire instrument, book/ticker/trade/system, and initial-state flag |
| `ts_local`, `recv_mono_ns` | Host Unix microseconds and monotonic nanoseconds sampled immediately after the WebSocket library returns the frame, before JSON decoding. These are application receipt times. |
| `ts_utc_est`, `offset_us` | Estimated UTC in Unix microseconds and reference minus host. Both are null without a usable reference. Estimates can step. |
| `clock_status`, `clock_source`, `clock_rtt_us`, `clock_age_ms` | Quality flag, selected source, estimated round trip and sample age |
| `clock_segment`, `clock_backstep` | Segment increases on a wall-clock reversal or a discrepancy of at least 50 ms against monotonic elapsed time. The journal locates each detected step. |
| `ts_exchange`, `ts_transaction` | Unix microseconds when supplied. Coinbase L2 uses envelope time and latest included level event time respectively. Trades carry transaction time. Timestamp precision varies by feed. |
| `bid_px`, `ask_px`, `bid_qty`, `ask_qty` | Current top of book or the separate ticker observation |
| `bid_prices`, `bid_sizes`, `ask_prices`, `ask_sizes` | Matched arrays from the best price outward after the complete book update. Units are venue-native. Inspect contract definitions before comparing sizes. |
| `price_changed`, `bbo_changed` | Change in bid/ask price only, or change in either price or displayed quantity. Initial snapshots are excluded. |
| `exchange_seq`, `checksum`, `id_status` | Channel-dependent sequence or trade ID, supplied Kraken CRC and Kraken trade ID continuity diagnostic. No invented sequence on channels without one. |
| `trade_uid`, `price`, `qty`, `is_buyer_maker`, `taker_side`, `trade_type` | Public executions. Coinbase maker side is converted to taker direction. Treat Kraken ID jumps as diagnostic and deduplicate within a venue by trade identifier before research. |
| `event`, `detail`, `metric_us`, `raw` | System event, message, optional measurement and opt-in accepted market frame |

For a memory-bounded Python read, run the following in the project folder.

```python
from read_data import batches

columns = ["recv_seq", "recv_mono_ns", "session_id", "bid_px", "ask_px", "bid_sizes", "ask_sizes"]
for table in batches("captures", "kraken_spot", "book", columns):
    first = table.slice(0, 1).to_pylist()[0]
    mid = (first["bid_px"] + first["ask_px"]) / 2
    print(first["recv_seq"], mid, sum(first["bid_sizes"][:5]))
    break
```

## Integrity and timing

- The `timers` entry in `run.json` names the wall and elapsed clocks. Version 2.0.3 uses `perf_counter_ns()` for receipt intervals, probe timing and sample age. Compare elapsed values only within a run. Windows Python 3.11 and 3.12 use `GetSystemTimePreciseAsFileTime` for UTC when available. Timer precision and agreement with an external reference are separate measurements.
- A difference over 5 ms between the wall and elapsed durations during a probe invalidates that sample. The check prints the reason and the journal retains it under `ping_unusable` or `ntp_unavailable`. A failed probe can coexist with a usable recent reference from another source.
- Kraken Spot v2 and Unified books use decimal-preserving CRC32 over the best ten levels on each side after all changes and truncation. At depths above ten, deeper levels do not have independent CRC coverage. A checksum failure invalidates the connection.
- Legacy Kraken books use their book sequence. Coinbase uses one sequence per WebSocket connection. Check every numbered envelope before filtering down to a single channel. Each numbered subscription response, heartbeat, book message, trade snapshot or trade update advances the connection counter once. A message can produce zero or several market rows. Sequence differences in saved book rows alone cannot diagnose a missing envelope. The check journal includes the initial message sequence for each connection. A gap, invalid side, missing initial state, empty or crossed book discards the session. A new connection starts from a fresh snapshot. There is no fabricated backfill.
- A quiet stream by itself does not prove missing packets. The report flags silences above 5 seconds for books, 30 for tickers and 60 for trades. It counts active UTC seconds, including snapshots. Median and P95 message intervals are approximate logarithmic histograms within a connection. Daily totals cover only the observed portion of each host UTC date.
- The recorder probes Cloudflare and Google using SNTP about every 120 seconds, and Kraken v2 via ping about every 20 seconds. The estimate uses the four timestamps for local send, server receive, server send and local receive. It favors low-delay NTP observations, expires samples after 180 seconds, rejects path delays above 500 ms and flags estimates above 100 ms round trip or 50 ms absolute offset. Large reference disagreements suppress the estimate. A clock step clears old references.
- Probes do not change system time. Network asymmetry, scheduling and differences between time services can affect offset estimates. The daily report tracks changes within the same clock segment and source. Treat them as drift indicators. A Kraken-only reference is not independent of the exchange.
- Offline tests use synthetic messages over local WebSockets, including sequence loss and reconstruction after reconnecting. Run the live check on the machine used for the study. No historical data or live market results are bundled.

## Specifications

- Kraken [spot v2 L2](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/book), [checksum](https://docs.kraken.com/exchange/guides/websockets/book-checksum-v2), [spot ticker](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/ticker) and [ping](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/ping)
- Kraken [Unified migration](https://docs.kraken.com/exchange/api-reference/unified-websocket), [book](https://docs.kraken.com/exchange/api-reference/unified-ws/book), [ticker](https://docs.kraken.com/exchange/api-reference/unified-ws/ticker) and [trades](https://docs.kraken.com/exchange/api-reference/unified-ws/trade)
- Kraken [original derivatives book](https://docs.kraken.com/exchange/api-reference/futures-websocket/book) and [ticker](https://docs.kraken.com/exchange/api-reference/futures-websocket/ticker)
- Coinbase [Advanced Trade message schema](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/advanced-trade-asyncapi.json), [public channels](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-endpoints), [Level 2](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/websocket/level2), [trades](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/websocket/market-trades) and [changelog](https://docs.cdp.coinbase.com/coinbase-app/introduction/changelog)
- [NTPv4 timing model](https://www.rfc-editor.org/rfc/rfc5905.html) and [Windows Time tools](https://learn.microsoft.com/en-us/windows-server/networking/windows-time-service/windows-time-service-tools-and-settings)
- [Python timer changes on Windows](https://docs.python.org/3.13/whatsnew/3.13.html#time) and [Windows high-resolution UTC](https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-getsystemtimepreciseasfiletime)
