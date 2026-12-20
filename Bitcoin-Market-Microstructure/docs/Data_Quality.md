# Recording integrity and market-data audit

## A · Kraken ticker and trade recording

The sealed recording covers 4 December 2026 at 10:11:25.337 through 7 December at 12:11:32.704 UTC on the host clock. Four independently partitioned feeds account for 53,328 Parquet files and 14,955,662 messages. The local ingest requires an orderly closing record. It checks each stream for receipt reversals, sequence ordering on ties, missing or invalid values, invalid quotes, nonpositive trade sizes and duplicate trade identifiers. It reconstructs availability from connection and retry events. Replays are pinned to the input archive and the private estimators.

| Stream | Messages | Parts | Sessions | Silences over limit | Limit |
|---|---:|---:|---:|---:|---:|
| Spot best quote | 11,661,541 | 13,338 | 9 | 6 | 5 s |
| Perpetual best quote | 1,055,444 | 13,336 | 9 | 6 | 5 s |
| Spot trades | 963,617 | 13,333 | 8 | 2 | 30 s |
| Perpetual trades | 1,275,060 | 13,321 | 9 | 3 | 30 s |

Exchange time led local receipt on 12,786,588 messages (85.50%). This precludes a common latency adjustment. The full recording has no within-feed exchange timestamp reversals. Silence can reflect trading inactivity. A live top quote needs a current connection and an age of at most five seconds. Five-second flows require the same active trade connection and a print within 30 seconds at each grid check. Full target windows use live spot states. The A1 and A2 split is an evaluation cut within A. No target crosses that cut or the unobserved interval between A and B.

At 5 seconds, 41,882 A1 candidates lose 5 to end-of-window censoring, 22 to the price path and 15 to missing features. In A2 the corresponding counts are 17,165, 5, 7 and 60. At 30 seconds the losses are 30, 97 and 15 in A1, then 30, 32 and 60 in A2. See [per-feed checks](../results/quality/ticker_capture.csv), [eligibility](../results/quality/ticker_counts.csv) and [B ticker eligibility](../results/quality/pool_counts.csv). The separate [A development and A1 diagnostics](../results/kraken/quality_by_feed.csv) end at the A1 boundary.

## B · Multi-exchange capture and storage

The two ZIPs contain a single ten-hour BTC Collector 2.0.3 recording. One embedded run_start precedes the four connections and one run_end reports complete. Local wall labels ran from 2026-12-19 22:18:33.614968 to 2026-12-20 08:18:37.402202 UTC. The authoritative ordering variable is recv_mono_ns relative to the first saved row. Its elapsed span is 36,003.0388101 seconds. The research grid uses the first 36,000 whole seconds. Setup and shutdown are not extra trading periods.

| Archive | Members | First–last receipt | Market rows |
|---|---:|---:|---:|
| 1 | 2,113 | 1–17,259,955 | 17,254,608 |
| 2 | 2,416 | 17,259,956–37,003,204 | 19,737,201 |

There are 37,003,204 rows, including 36,991,809 market records and 11,395 system events. The stored 36,167,368 books include both delivery paths of the perpetual. Feed counts describe capture volume. They cannot be summed into a count of independent economic updates.

The seam after part 2,113 is 26.752 ms on the monotonic clock. Global receipt numbers are consecutive at the seam and throughout. The two archives were processed in numeric part order. The two upload sizes do not define development or holdout sets.

## Checks performed

1. Read every ZIP member and validate the stored CRC32. The 4,529 Parquet payloads have distinct SHA-256 digests, contiguous filenames, matching hour labels and compatible v2.0.3 metadata. Independent ZIP inventory and a second page pass agree on all rows. See archives, inventory, pages, schema and parts.
2. Read all Arrow fields with Parquet page checksum verification enabled, then run full Arrow validation. Check each receipt number, monotonic order and wall clock continuity across every part. Recorded frame IDs permit ties for multi-row messages. No backward steps or skipped retained frame IDs occurred. All 37,003,204 records reconciled to 36,991,809 market observations and 11,395 system records.
3. Independently validate every reconstructed ladder and update flag. Each side contains 25 finite positive prices and quantities, bids descend and asks ascend strictly. Best quotes are uncrossed and agree with the four scalar fields. There were zero failures across 36,167,368 states. The reset observations initialize state and contribute no order flow.
4. Recalculate top-ten Kraken CRC32 from the displayed prices and quantities using asks followed by bids, with fixed precision of 1 and 8 decimals on spot and 0 and 4 on unified perpetual. Strip decimal points and leading zeros. Every one of 15,070,905 checks matched, with zero scale violations. The checks apply only to the published top-ten checksum. The remaining levels and the other interfaces have structural validation.
5. Count each quote stream independently. Reconcile trade-side indicators, positive price and quantity, trade identifiers and repeat payloads. Inspect connection-level sequences and all clock and scheduler events. The saved raw field was null throughout. These steps validate the saved states and the observed path between them. The original exchange messages would be needed to reconstruct a missing or rejected delta.

### Additional files that would close the remaining provenance gap

The supplied ZIPs contain Parquet payloads only. Original **parts.jsonl** and **run.json** from the same capture directory would allow verification against the recorder’s own SHA-256 list, phase, feed metadata and totals. See [optional sidecar validation](Reproduction.md). Journal and heartbeat copies are optional because the embedded system records are present. Independent proof of every original exchange message would also require a raw wire log including controls and rejected frames if it exists. A locally regenerated manifest cannot establish original-byte authenticity. The evidence shows no missing numbered part.

## Publication and continuity

| Market | Book frames/s | Book best-quote changes/s | Book price changes | Ticker frames/s | Ticker best-quote changes | Trade observations |
|---|---:|---:|---:|---:|---:|---:|
| Kraken spot | 78.173 | 7.782 | 74,032 | 7.782 | 280,147 | 40,309 |
| Unified perpetual | 340.464 | 17.233 | 152,362 | 0.973 | 30,427 | 54,384 |
| Legacy perpetual | 568.939 | 17.233 | 152,362 | 1.608 | 35,676 | 54,384 |
| Coinbase spot | 17.074 | 5.544 | 41,070 | absent | absent | 302,322 |

Rates use 36,000 seconds. A change to displayed size alone counts as a best-quote change. Initial seeds do not count as changes. Counts are messages for books, accepted prints for trades and retained frames for ticker rates. Legacy and unified are separate delivery paths for the same contract. Sorting the two trade streams by receipt order and pairing them by position matched all 54,384 on price, size, aggressor direction and exchange millisecond. Their IDs have different formats. Unified minus legacy receipt difference had median +19.145 ms and 5th–95th percentiles −223.699 to +275.826 ms. They were never summed as independent flow.

Every session with a quote stream started from a snapshot. The legacy depth sequence advanced by one on every subsequent retained update. Kraken trade ID status contained no jumps. Coinbase sequence numbers apply to the entire connection. The four sessions had zero reversals after collapsing prints by frame. Between retained market frames, 35,998 sequence numbers were unrepresented. The supplied collector code validates the combined sequence before dropping controls, heartbeats and trade snapshots. No sequence-gap system event was recorded. Missing numbers among retained market rows cannot be classified individually.

A gap in an event-driven feed can reflect inactivity. Consecutive book receipts more than one second apart occurred 1,151, 34, 17 and 47 times on K, P, L and C respectively. Gaps longer than five seconds numbered 0, 0, 1 and 3. Spot trades had two gaps above 30 seconds and unified perpetual trades had 34. Frozen scoring applies a conservative trade-continuity screen. The 105-input models allow an empty recent trade interval to represent zero activity if the book and session are valid.

## Coinbase incident analysis

All times in the following table are host UTC labels on 20 December. Gap duration runs from the preceding book to the new snapshot. The first post-snapshot live update is measured separately. Gross intersections count one-second decision windows stretching from 11 seconds before the decision through the five- or 30-second target.

| Snapshot | Incident | Gap | To live | Gap grid ticks | Gross 5 s / 30 s | Split |
|---|---|---:|---:|---:|---:|---|
| 00:39:12.849 | Same-connection reseed | 5.008 s | 709 ms | 5 | 21 / 46 | Train |
| 05:54:27.558 | Reconnect | 7.529 s | 125 ms | 8 | 24 / 49 | Validation |
| 06:04:52.191 | Reconnect | 9.223 s | 147 ms | 9 | 25 / 50 | Validation |
| 06:28:44.315 | Reconnect | 4.025 s | 197 ms | 4 | 20 / 45 | Test |

The recorder observed a missing close frame in all three disconnects. Transport, route, venue and client causes cannot be separated. One loop-lag mask overlaps the third incident. Every reset terminates the previous reconstruction. Exclude inactive states through the seed and require a fresh history for features. For Coinbase targets, also reject a return spanning a break. Never interpolate a return across an outage. The strict rule also rejects a stale interior. For the five-second conditional test, removing decisions and outcomes within 60 seconds of those Coinbase break markers retained 6,084 spot and 6,168 perpetual labels. Gains remained 2.62% and 3.89%.

There were 308 duplicate Coinbase IDs in six receipt batches. All occurred before the first reseed. Repeat IDs had consistent price, size, transaction timestamp and side. The pipeline kept the earliest receipt, leaving 302,014 unique Coinbase trades. Among 59,427 decreases of the recorded trade timestamp, 59,424 occurred within a single frame and the remaining three coincided with repeated IDs. The largest decrease was 22.747 s. No negative trade age was recorded. Sorting on exchange timestamps would have exposed some events earlier than their receipt.

## Timing uncertainty

| Book timestamp | Median apparent age | 95th percentile |
|---|---:|---:|
| Kraken spot | 241.497 ms | 660.785 ms |
| Kraken perpetual | 303.970 ms | 673.717 ms |
| Legacy perpetual | 296.417 ms | 634.252 ms |
| Coinbase message | 110.337 ms | 377.483 ms |
| Coinbase latest included level event | 148.679 ms | 416.938 ms |

Age is host wall time minus the indicated source timestamp on live updates. A Coinbase level event may pertain to a deeper price. The message, matching-engine and publication conventions differ across feeds. The observed median age differences motivate the simulated delays. No observation is advanced by any estimate of transport time.

The host wall clock advanced 748.424 ms more than monotonic elapsed time over the sample, a relative difference of 20.788 ppm. This does not identify either clock’s absolute error. There were 3,131 clock samples, 213 NTP unavailability events and 834 unusable venue ping samples. Median NTP RTT was 151.368 ms on Cloudflare and 158.836 ms on Google. Clock status across all rows was high_rtt 36,990,978, offset 12,220 and unverified 6. There was no low-RTT reference sample sufficient to identify one-way latency. The study accepts high_rtt for receipt order, with offset and unverified ineligible at checked quote endpoints. It never shifts features by clock correction. Prior rolling history still uses retained events in receipt order.

There were 57 scheduler warnings, median 125 ms, maximum 265 ms. For a warning at u reporting lag L the principal retrospective quality mask is [u − L − 250 ms, u + 250 ms]. This excludes whole feature and label windows intersecting the mask. It is a sample-quality decision after observation. The available-state control uses only warnings already emitted at the decision and does not censor a quiet future.

## Exclusion accounting

The table gives incremental losses in application order. Rows are decision times and not raw market events. Known intervals can overlap, so changing order can change attribution. The label checks differ by target. At each horizon the forecast models and venue subsets share the same retained rows per target.

| Step | 5 s | 30 s |
|---|---:|---:|
| Candidate whole seconds | 36,000 | 36,000 |
| Warm-up and recording end | −16 | −41 |
| Scheduler and clock masks | −924 | −2,248 |
| K seed or session | −2 | −2 |
| K current live state | −20 | −20 |
| K recent continuous freshness | −1,966 | −1,902 |
| P recent continuous freshness | −39 | −39 |
| C session and seeds | −45 | −45 |
| C recent continuous freshness | −64 | −61 |
| Other source checks | 0 | 0 |
| K target path and endpoints | −289 | −309 |
| K retained before split purging | 32,635 | 31,333 |

For P the final path and endpoint losses were 0 + 9 and 0 + 22. For C they were 11 + 13 and 81 + 25. The corresponding retained counts were 32,915 / 31,620 and 32,900 / 31,536. K lost a further 5 / 30 labels at the six-hour split and 3 / 23 at the eight-hour split. The final refit through hour eight recovers labels at hour six that had matured by refitting.

All rule-level counts, including zero losses, appear in the filters and counts CSV files. Each row lists the before count, incremental removal and remaining count. An eligible-grid row starts a separate mask. Some strict checks repeat for the two different sources. These are parallel comparisons. Never add their exclusions. The actual matched and subset sample sizes are also stored in every contrast. For orders the ledger first handles common forecast and quote availability. Separate unpriced, unfilled entry and unpriced exit columns give strategy and size attrition.
