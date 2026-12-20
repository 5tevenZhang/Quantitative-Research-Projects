# Bitcoin Market Microstructure and Quantitative Trading Research

**Cross-Exchange Price Discovery, Short-Horizon Return Forecasting and Execution Optimization**

Steven Zhang · Ongoing Independent Research

How much can a Bitcoin trader learn from another exchange before the information becomes stale? I built a receipt-time replay system to study approximately **84 hours across two recording periods**. A 74-hour Kraken panel supports out-of-period forecast tests. Ten hours of simultaneous Kraken and Coinbase order books let me measure what another market adds after controlling for the information already available on Kraken.

[Read the research report](reports/Bitcoin_Market_Microstructure.pdf) · [Run the notebooks](notebooks/) · [Explore the implementation](src/) · [Inspect the results](results/) · [Market data collector](collector/)

## Key findings

| Question | Evidence | Interpretation |
|---|---|---|
| Does a short-horizon model generalize? | A frozen tree produced **2.68% R²** and **0.182 Pearson IC** over 93,023 eligible five-second ticker forecasts. The 95% block interval for R² is 2.14%–3.25%. | The pooled estimate uses complete out-of-sample pairs across three windows. At 30 seconds, Ridge R² was 0.33% with an interval spanning zero. |
| Does Coinbase add information? | In the two-hour depth test, five-second Ridge MSE fell **2.62%** for Kraken spot (n = 6,186) and **3.83%** for the perpetual (n = 6,271) after both Kraken markets were included. | Both gains were positive in eight of eight blocks. Holm-adjusted p = 0.09375 across 12 tests. The finding remains exploratory. |
| Can forecasts improve execution? | On 6,980 required 0.001 BTC orders, model timing saved **0.102 bp** against TWAP [0.075, 0.128] at 100 ms and 5 bp per side in displayed-book replay. | Results depend on the liquidity convention. The same fee exceeded the directional break-even level of 0.289 bp per side for 119 strong-signal trades. |

![Conditional reduction in forecast error for each of six directed relationships at five and thirty seconds](figures/01_information.png)

*Add each source to a model that already sees both other markets. Positive values indicate lower mean squared error. The bars are pointwise paired 95% time-block intervals. The experiment measures information available at the collector.*

[Conditional estimates](results/cross_exchange/families.csv) · [Ticker forecasts](results/forecasting/pooled_scores.csv) · [Execution comparisons](results/execution/saving.csv) · [Directional simulations](results/execution/directional.csv)

## Data and infrastructure

| Panel and recording dates in UTC | Coverage | Market records | Eligible use |
|---|---|---|---|
| A · 4–7 December 2026 | 74 h of Kraken BTC/USD and PF_XBTUSD best quotes and trades | 14,955,662 messages in 53,328 files | 57.60 h development, 11.63 h A1 evaluation, 4.77 h A2 evaluation |
| B · 19–20 December 2026 | 10 h of Kraken spot, the same perpetual and Coinbase BTC-USD, with 25 book levels per side | 36,991,809 market rows plus 11,395 system records in 4,529 files | Frozen transfer, depth, cross-market forecasting, delivery controls and execution |

A message, a reconstructed book state and a forecast origin are different units. The panels are discontinuous. Coinbase and full depth are available only in B. The two perpetual interfaces represent one contract. All 54,384 prints match by price, quantity, side and exchange millisecond. I use the unified feed for estimation and substitute legacy data as a sensitivity check.

![Workflow from receipt and validation through session-aware replay, model comparison and execution simulation](figures/10_architecture.png)

All 15,070,905 available Kraken book checksums matched. Three Coinbase reconnects and one in-session reseed split its book history. The replay removes duplicate trades and checks receipt order, crossing, freshness, scheduler stalls and complete target windows. Local receipt order determines predictive availability. B uses monotonic nanoseconds. Exchange timestamps are diagnostics.

[Data quality and attrition](docs/Data_Quality.md) · [Feed definitions](collector/DATA.md) · [Recorder instructions](collector/README.md)

## Short-horizon forecasting

I use queue imbalance, spreads, relative prices and signed trade flow in the six-input transfer model. The three-market panel adds multi-level order-flow imbalance, liquidity concentration, replenishment, trade intensity, volatility, quote activity and staleness across 105 features. Depth reduces five-second spot loss by 6.51% [5.02%, 8.24%] with spot alone. That contribution falls to 0.20% [−1.01%, 1.14%] given all three markets on the same 6,186 test decisions.

![Five- and thirty-second ticker results across the three evaluation windows and pooled observations](figures/11_transfer.png)

The frozen estimates use the same six features and a spot ticker target. I combine completed pairs and recompute the metrics. Separately, OLS, Ridge and gradient boosting use expanding validation and a purged chronological 60/20/20 design on B. Across ten horizons from 100 ms to 60 s, results vary by venue and horizon. At five seconds the spot tree reaches 21.19% R² in the two-hour panel test. Its loss reduction relative to Ridge has a 95% interval of −2.59% to 4.99%. At 30 seconds every fitted model has negative R² on the perpetual and Coinbase.

[Feature dictionary](docs/Data_Dictionary.md) · [Model specifications](docs/Methodology.md) · [Full scores](results/forecasting/scores.csv) · [Ablations](results/forecasting/ablation_adjusted.csv)

## Cross-exchange price discovery and latency

The Kraken perpetual ticker publishes about 0.97 frames per second. The book produces 17.23 best-quote changes per second. The spot advantage in a 250 ms quote-refresh experiment falls from 0.01345 to 0.00534 in ΔR² when substituting book-derived quotes on 34,678 matched B decisions. The book interval includes zero.

![Conditional Coinbase gains under delayed inputs, matched observations, strict freshness and fixed parameters](figures/05_delay.png)

Adding 131 ms to Coinbase reduces the five-second spot gain to 0.49% [−1.10%, 1.71%]. Adding 193 ms leaves 0.98% [0.53%, 1.57%] for the perpetual. At 500 ms both point estimates are negative. Different batching and clock conventions and high NTP round-trip times prevent these scenarios from identifying one-way transit time or economic price leadership.

[Delivery experiment](notebooks/04_Cross_Exchange_Price_Discovery.ipynb) · [Matched delay estimates](results/cross_exchange/conditional_delay.csv) · [Quote refresh](results/cross_exchange/refresh.csv)

## Predictive-signal decay

Hold the forecast fixed and delay both endpoints of its five-second return. For strong frozen signals the mean signed move reaches half its initial value after 530 ms in A1 and 974 ms in A2. In B the two-second grid does not resolve the crossing. Requiring a longer common path gives 2.06 s [1.33, 3.57] on 1,151 signals. A single execution deadline would hide variation across activity and liquidity conditions.

[Decay notebook](notebooks/05_Predictive_Signal_Decay.ipynb) · [Fitted and empirical half-lives](results/signal_decay/half_life.csv) · [Regime estimates](results/signal_decay/regime_decay.csv)

## Execution optimization and adverse selection

Compare immediate, seeded random, TWAP, signal-based and depth-aware release policies on matched orders. Walk displayed ladders, cap available size and record unpriceable orders. At 5 BTC, 100 ms and 5 bp per side, only 2,645 of 6,980 attempts can be priced across all five rules. A residual-cost sensitivity at 0.001 BTC removes the estimated TWAP advantage of model timing.

![Directional net returns against a grid of release delays and per-side transaction fees](figures/07_costs.png)

For 119 strong 0.001 BTC directional round trips in B at 100 ms, gross P&L is $0.32 and net P&L is −$5.22 at 5 bp per side. Fees are scenarios. Estimated timing savings from adding Coinbase are 0.011 bp [−0.017, 0.039] on 1,236 test orders.

On 38,971 B prints, passive markouts after aligned aggressors are 0.952 bp worse at five seconds [gap −1.463, −0.476]. The same sign appears in both Kraken ticker windows. Pre-print risk ranking improves descriptively with Coinbase, but the loss interval crosses zero. These are observed trades. The replay cannot establish hypothetical queue positions, fills, rebates or actual market impact.

[Execution notebook](notebooks/06_Execution_Optimization.ipynb) · [Adverse selection](notebooks/07_Adverse_Selection.ipynb) · [Priceable orders](results/execution/timing.csv)

## Statistical robustness and limitations

Training labels mature strictly before the next split. Each comparison fixes eligible observations and uses paired time blocks to preserve local dependence. The release includes calibration, non-overlapping phases, rolling results, feature importance, refitted ablations and multiplicity checks. Relative MSE reductions differ from percentage-point changes in R².

The final B test contains just eight 15-minute blocks. Even unanimous block signs yield a minimum two-sided p of 0.0078125, above the first Holm threshold of 0.05/12. Prior examination makes these results exploratory. The source recorder manifests and full wire stream are unavailable for B, limiting independent provenance checks. Public notebooks reproduce aggregate analysis. Event replay and model estimation require private inputs.

## Future research

I plan to collect **more than one additional week** of continuous multi-exchange data to test whether Coinbase adds unique predictive information beyond Kraken spot and perpetual futures across independent trading days. I will lock features, hypotheses and evaluation rules before reviewing outcomes. Matched delivery and publication frequency, liquidity, depth, volatility, trading intensity, time of day, model sensitivity and economic significance are central to that test.

[Confirmatory protocol and research priorities](docs/Future_Research.md)

## Repository guide and reproduction

| Location | Contents |
|---|---|
| [collector](collector/) | Public-feed adapters, order books, clock checks, Parquet writer and offline tests |
| [src](src/) | Ingestion, features, model evaluation, inference, replay and publication code |
| [notebooks](notebooks/) | Seven executed analyses with figures embedded |
| [results](results/) and [figures](figures/) | Aggregate evidence and charts |
| [reports](reports/) and [docs](docs/) | Research paper, methodology and data interfaces |
| [tests](tests/) | Synthetic mechanics, statistical reconciliation and notebook checks |

Run from this directory with Python 3.12. The following commands use no live market connections.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src\demo.py
.\.venv\Scripts\python.exe src\notebooks.py
.\.venv\Scripts\python.exe src\report.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
~~~

[Complete offline instructions and private replay interface](docs/Reproduction.md)

## Research archive and version history

**v2.0** is the integrated study. The [completed v1.0 Kraken research](archive/Kraken_74h/) remains available at its [preserved commit](https://github.com/5tevenZhang/Quantitative-Research-Projects/tree/78cffe66657d304447f43a9f9b1b638af2812690/Bitcoin-Market-Microstructure/). See the [archive](archive/) for the historical material and repository history.
