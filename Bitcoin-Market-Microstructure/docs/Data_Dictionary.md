# Data dictionary

## Panels and units

| Key | Instrument | Inputs |
|---|---|---|
| K | Kraken BTC/USD | Spot book, ticker and prints |
| P | Kraken PF_XBTUSD | Unified book, ticker and prints |
| L | Same perpetual | Legacy replacement only |
| C | Coinbase BTC-USD | Book and market trades |
| Kt, Pt, Lt | Respective tickers | Receipt-time top of book |
| KP, KC, PC, KPC | Feature sets | All included markets plus their pairwise discrepancies |

The four A inputs are bookTicker and aggTrade for each Kraken instrument. Integer microseconds ts_local give receipt time. recv_seq resolves ties. ts_exchange is for diagnostics. Quotes use bid_px, ask_px, bid_qty and ask_qty. Trades use trade_uid, price, qty and is_buyer_maker. session_id and the connection event journal govern eligibility. See [the loader](../src/ticker.py).

B uses the [collector schema](../collector/DATA.md). A book row is a reconstructed state after an accepted update. Frame and receipt counts can differ because trade frames can contain several prints. Clock fields are diagnostics. Keep quantities in venue units and use BTC for simulated spot orders. Positions and P&L in the simulator are hypothetical. Prices are USD per BTC. One basis point (bp) is 0.0001 in fractional return.

The A feature set is defined in [Methodology](Methodology.md). A has no multiple ranks or Coinbase. B can supply both the six-input transfer and the panel below. A five-second imbalance and a five-second future return have opposite orientations in time.

## Feature dictionary

The all-market design has 105 columns. The columns table records the group, markets and inclusion in the two best-quote variants. All rolling quantities use right-inclusive trailing windows. For cumulative features, differences use the interval (t−w, t]. Trades are signed buy +1 and sell −1 by aggressor. An empty trade window contributes zero. Signed heavy-tailed inputs use sign(x) log(1+|x|).

| Family | Definition |
|---|---|
| price | One- and five-second log returns in bp. |
| queue | Q1 and log(1 + combined size at the two touches). At depth k, Qk = (Bₖ − Aₖ)/(Bₖ + Aₖ) for cumulative displayed bid and ask quantities. |
| microprice | Distance of queue-weighted midpoint from m in bp, equal to Q1 times half-spread in bp. The price itself is (ask × bid size + bid × ask size) / total size. Including both would duplicate one signal. |
| spread | Relative spread and log-one-plus one-second counts of book updates, best size or price changes, and price-only changes. |
| freshness | Log-one-plus ms since last book state and last best-quote change. |
| trades | Five-second signed volume ratio, signed volumes over 1 and 5 seconds, trade counts over 1 and 5 seconds and five-second volume. |
| volatility | Square root of the sum of the preceding ten squared one-second log returns in bp. |
| ofi | Rank-one displayed order-flow imbalance over 1 and 5 seconds. |
| multi_q | Cumulative imbalance at ranks 5, 10 and 25. |
| multi_ofi | One-second cumulative rank OFI at ranks 5, 10 and 25. |
| shape | Total displayed depth, share at the touch, outer width in bp and bid-side price distance per unit of depth less ask-side equivalent, scaled by 10,000/m. |
| replenishment | Signed additions and removals at matching price and rank, accumulated over one second. Bid minus ask for each. These are displayed changes. A cancellation cannot be identified separately from a trade. |
| basis | Kraken perpetual minus Kraken spot log price in bp and one- and five-second changes. |
| cross_spot | Coinbase minus each Kraken instrument, levels and changes over 1 and 5 seconds. Relative prices are algebraically related and group attributions can be shared. |

At each rank, add new bid size if bid did not fall, subtract old bid size if bid did not rise, subtract new ask size if ask did not rise, and add old ask size if ask did not fall. At unchanged prices the net is the quantity change with bid-positive and ask-negative signs. Rank movement can mix queue rearrangements with actual flow. Sum to the desired depth and through time, with zero contribution from a seed. Depth summaries are retained at single precision between streaming and accumulation, then accumulated in double precision. Price, trade and execution calculations use double precision.

L1 omits multi_q, multi_ofi, shape and replenishment. It retains update activity derived from the full feed. The more restrictive best-quote control also removes book update count and last book age for every venue. This still observes best-quote changes on the high-frequency book. It is distinct from a throttled ticker.


## Reading tables

- [Forecasts](../results/forecasting/) use h in milliseconds for panel and model-bridge tables. Pooled and frozen tables use seconds. The `model_bridge` table intersects the book-transfer and panel screens before fitting. A training count of zero identifies a frozen estimator with no local fitting.
- [Cross-market results](../results/cross_exchange/) use milliseconds except the quote-refresh comparisons in seconds. Restricted and expanded name the two information sets. Positive gain_pct favors expanded. Positive refresh delta_r2 favors current spot. Adjusted p-values are family specific.
- [Decay](../results/signal_decay/) uses elapsed milliseconds, signed movements in bp and fractional retention. Blank empirical half-lives indicate an unobserved crossing. Blank resampling limits mean no interval was estimated.
- [Execution](../results/execution/) uses delay in ms, fee per side in bp and markout horizon in seconds. Whole means eligible B decisions throughout ten hours. Test means final two hours. Never combine two policy scenarios as if they were different orders. Blank net values or incomplete rows cannot establish strategy profitability.
- [Kraken tables](../results/kraken/) retain A design-specific estimates, including original holdout denominators and model selection. [Quality](../results/quality/) counts raw messages, states and exclusions separately. All R², IC, AUC, accuracy and retention fields are fractions. Losses use bp². Gain percentages are relative to restricted MSE.
- [Column map](../results/forecasting/columns.csv) maps every model input to its family. [Correlations](../results/forecasting/correlations.csv) contains the 60 largest absolute Pearson pairs among 105 features in the first six hours on the K five-second fit mask. Regime splits use training medians of transformed inputs. The lower group includes ties. Groups below ten observations are omitted.
