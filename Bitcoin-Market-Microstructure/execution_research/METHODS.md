# Study design and limits

## Data and model

The ZIP has 53,328 Parquet partitions and one recorder log. All 14,955,662 messages match the final sealed count, by stream as well as in total. The ingest reads the ZIP directly, checks monotonic receipt order with sequence tie breaks, rejects bad records, and checks trade identities. The cache is keyed by SHA-256. Times below use the local recorder clock expressed in UTC. Intervals are left closed and right open.

| Use | Start, UTC | Stop, UTC | Messages |
|---|---|---|---:|
| Development | Dec 4 10:11:25.337000 | Dec 6 19:47:25.337000 | 12,728,202 |
| Original evaluation | Dec 6 19:47:25.337000 | Dec 7 07:25:27.898391 | 1,567,797 |
| Extension | Dec 7 07:25:27.898391 | Dec 7 12:11:32.703588 | 659,663 |

The historical training boundary was set 564 microseconds before the recorder start. All dates are December 2026. The extension includes the end of the originally planned 72-hour window and the subsequent two hours. It follows immediately after the original evaluation. Treat it as a separate descriptive check within the same run. The execution choices and stress tests are exploratory.

The model sees the best bid, ask, and their displayed quantities for Kraken spot BTC/USD and PF_XBTUSD perpetuals, plus each market's trade quantity and aggressor side. Decision times are whole UTC seconds. At each grid point use the last receipt at or before that point, with the latest receive sequence breaking ties. A quote must belong to the active connection and be at most five seconds old. Trade windows require connected observations no older than 30 seconds at each grid point and no reconnect over the window.

Six inputs enter the histogram gradient boosting regressor in this order.

1. Spot queue imbalance, (bid size − ask size) / (bid size + ask size).
2. Spot spread, 10,000 × (ask − bid) / midpoint.
3. Perpetual queue imbalance.
4. Basis, 10,000 × log(perpetual midpoint / spot midpoint).
5. Spot buyer-initiated volume minus seller-initiated volume divided by total volume over (t−5s, t]. A clean empty window scores zero.
6. Perpetual signed volume imbalance using the same window.

The target is 10,000 × log(spot midpoint at t+5s / spot midpoint at t). Require a continuous spot connection and valid midpoints at each grid second. Fit the 206,810 fully observed development rows whose labels mature before the split. See TREE in capture.py for the original parameters, including 120 iterations, learning rate 0.05, maximum depth 3, seven leaves, L2 of 10 and random seed 17. There is no refit on either evaluation period.

The legacy check hashes the concatenated little-endian int64 decision times and float64 forecasts at all 41,845 original origins. The full log revealed five additional labels interrupted by reconnects, leaving 41,840 historical scores. The forecast digest still covers those five timestamps. The 17,093 extension observations have valid labels under the same screen. Signal availability uses only current and past observations. Analysis-specific rules below explain why sample counts differ.

## Timing assumptions

The exchange timestamp preceded or followed the recorder timestamp inconsistently. In the original evaluation 99.96% of spot quotes had an exchange timestamp ahead of local receipt. No negative network delay is inferred. Every replay uses receipt order, even across the two connections. A delay of L ms means looking at the last visible quote as of the scheduled time plus L. It is a sensitivity scenario. Client receipt time cannot recover the matching engine book, packets in flight, actual order routing or exchange processing time. A recent trade message can reflect an execution that predated the model decision at the exchange.

For uncertainty, draw 5,000 resamples of 15-minute elapsed blocks with replacement within each period, seed 1701. The original and later periods contain 47 and 20 blocks, including partial blocks. Resample all observations in each selected block and recalculate means by observation count. Paired calculations draw the same blocks for both groups. Report the 2.5% and 97.5% empirical quantiles. Intervals are descriptive, conditional on this model and recording, without adjustment for testing several scenarios.

## Delay and crossing costs

Keep each five-second window intact and shift both endpoints by 0, 10, 25, 50, 100, 250, 500, 1,000 and 2,000 ms. Hold the forecast fixed. Use a common sample across delays with valid connected spot observations through t+7s. Strong and extreme forecast cutoffs are 1.412685989 and 2.770891552 bp in absolute value. They come from the 90th and 99th percentiles of the 77,271 out-of-fold development forecasts, fixed before this replay. No realized-return filter enters an order decision.

A signed midpoint move is the log return multiplied by forecast sign. An optimistic gross crossing return is the signed change between opposing touches divided by the entry midpoint. A displayed-size subset requires 0.001 BTC on both legs, so it conditions on future liquidity. Neither measure is a cumulative trading return. These windows overlap.

## Execution timing

The 10-second UTC grid keeps orders separate. At each valid arrival consider a buy and a sell independently. Weight both sides equally even if most forecasts have the same sign. Release one 0.001 BTC order immediately, once at a uniformly sampled slot from 0 through 4 seconds (seed 71), or according to the initial signal. Release immediately if side × forecast is nonnegative, otherwise release at second 4. The TWAP comparator sends five 0.0002 BTC slices at seconds 0, 1, 2, 3 and 4. Apply the same delay to each release, capped at one second in this experiment. Repeat child orders against an unchanged receipt consume size already used by earlier children.

Implementation shortfall in bp is 10,000 × side × (execution price − arrival midpoint) / arrival midpoint, plus the fee in bp times execution price divided by arrival midpoint. Buy side is +1. Sell side is −1. Positive cost is worse. Savings subtract signal cost from comparator cost. Use only schedules with all five quoted times in the same live session. The 100 ms comparison omitted four of 8,372 original parent-side scenarios and none of 3,422 later scenarios. No order outcome determines the release rule.

With only top-of-book data, the execution price beyond displayed size is unknown. The base case prices displayed units at the best quote and charges 2 extra bp on the residual only. Alternative assumptions use 0 or 10 bp and sizes of 0.0005 or 0.01 BTC. These are stresses, not measured impact. The common-size subset requires enough displayed quantity for all schedules and is a retrospective sensitivity check.

## Directional benchmark

At each eligible ten-second grid time, buy after a positive forecast or sell from existing inventory after a negative one. The baseline uses every sign. Repeat with the two fixed cutoffs. Enter 0.001 BTC at the delayed ask or bid only when the entire size is visible. Schedule the offsetting trade five seconds after entry. Charge the residual assumption on short exit depth. If the feed is offline or stale at exit, use the first valid quote after the scheduled exit, flag the event and block overlapping positions. Keep exits that cross a reconnect, report them separately, and fail if any position remains unpriced.

The overlay assumes prefunded USD and BTC. Dollar results compare to idle holdings, excluding their own price fluctuations. Gross P&L is quantity × side × (exit − entry). Fees apply to both traded notionals. The 5 bp assumption corresponds to the Pro 5 spot taker example in [Kraken's schedule](https://support.kraken.com/articles/cross-platform-fee-tier-changes). This is a scenario, with no assertion of account eligibility. Alternative fees are 0, 0.1, 1 and 10 bp per side.

Turnover counts both legs. Turnover multiples use a $1,000 reference. Drawdown uses closed-trade incremental P&L, starting at zero. Profit factor divides gains by absolute losses. Fee capacity divides gross P&L by total turnover in basis points, so a negative number implies a required rebate. Sharpe divides mean P&L by its sample standard deviation across complete 15-minute blocks, including zero blocks and assigning each trade to its decision block. It uses a zero hurdle with no annualization. Exposure is the fraction of observed time in a position.

## Passive trade outcomes

Use each reported spot trade and the last available whole-second prediction strictly before its receipt minus the scenario delay, at most one second old at that adjusted time. Require an uninterrupted spot book from prediction through the five-second mark. Take the last midpoint strictly before trade receipt to remove same-timestamp ambiguity. For buyer-initiated trades set a = +1, and for seller-initiated trades a = −1.

- Passive markout = 10,000 × a × (trade price − subsequent midpoint) / pre-trade midpoint.
- Initial edge = 10,000 × a × (trade price − pre-trade midpoint) / pre-trade midpoint.
- Adverse move = initial edge − passive markout.

A positive markout favors the passive side. Aligned trades have a × prediction > 0. The strong filter uses a × prediction ≥ 1.412685989 bp. Groups can overlap. The matched comparison averages each side within a forecast second and then weights seconds containing both directions equally. This controls for bursts of prints within a second while changing the sample. Observed public trades reveal neither individual placement, queue priority, fill probability nor the inventory of any one participant. Quote-side exposure is a hypothetical share of side decisions, not a fraction of orders filled.

## Table map

| File stem in results/ | Interpretation |
|---|---|
| capture, forecasts | Message reconciliation, clocks, gaps and five-second scores |
| latency | Common-window midpoint and best-price sensitivity |
| timing, benchmarks, sides | Shortfall, paired savings and buy/sell split |
| depth | Order-size and residual-cost scenarios |
| directional, pnl | Round-trip accounting, risk metrics and cumulative block P&L |
| passive, exposure | Print-level group summaries and flagged quote decisions |
| alignment, within_second | Sign comparison across prints and matched seconds |
| passive_contrast | Strong adverse forecast filter versus all remaining prints |
