# Bitcoin Market Microstructure and Short-Horizon Return Forecasting

**Steven Zhang** · Kraken BTC/USD spot and PF_XBTUSD perpetual futures

If one quote feed is 250 milliseconds behind, which feed would you refresh first to forecast the next five seconds of spot returns?

In this sample, **refreshing spot quotes gave the larger improvement**. Spot quotes also updated more often. Giving equal weight to spot-only and perpetual-only updates reduced the estimated advantage by 43%. When both feeds updated, the confidence interval included zero. The evidence leaves open which market leads price discovery.

[Quote refresh study](research/quote_refresh.ipynb) · [Holdout evaluation](research/holdout.ipynb) · [Execution and adverse selection](execution_research/) · [Research report (PDF)](execution_research/BTC_Execution_Research.pdf) · [Live collector](collector/) · [Forecast figures](figures/)

![Forecast accuracy as the simulated delay increases for each feed at five and thirty seconds](figures/delay_curves.png)

*The curves show what happens when both quote feeds age and only one gets refreshed. At five seconds, the gap widens as the delay grows.*

## Data collection and feature extraction

I collected 14,955,662 messages from four Kraken WebSocket streams over 74 hours in December 2026. The original forecasting study used the first 14,295,999 messages. The execution study also covers the remaining 659,663 messages. Separate connections recorded best quotes and individual trades for spot and perpetual markets. The [collector](collector/) saved timestamped messages in partitioned Parquet files.

At each one-second decision time, I used the latest eligible quotes and the previous five seconds of trades. [features.py](features.py) shows how I built the six inputs, resolved simultaneous updates and excluded labels that crossed connection gaps. The target was the forward spot midpoint log return in basis points, `10,000 × log(mid[t+h] / mid[t])`.

## Quote freshness experiment

During development, I compared two forecasts at matched decision times. One used fresh spot quotes and delayed perpetual quotes. The other reversed the delay. Positive differences in R² favor refreshing spot.

| Five-second forecasts | ΔR² | Paired 95% interval |
| --- | ---: | ---: |
| Observed update frequencies | +0.00390 | [+0.00189, +0.00647] |
| Balanced one-sided updates | +0.00221 | [+0.00045, +0.00442] |
| Both markets updated | +0.00228 | [−0.00125, +0.00647] |

There were 29,485 spot-only updates and 9,882 perpetual-only updates. A feed that updates three times as often has more opportunities to improve a forecast. This exploratory analysis used development data only. At 30 seconds the comparison was inconclusive.

![Five-second advantage of refreshing spot across model specifications and update conditions](figures/control_intervals.png)

The [feature decomposition](figures/return_alignment.png) separates the first second of the return from the remaining four seconds.

## Kraken holdout results

I used three expanding-window validation folds over 57.6 hours. Each training label had to mature before the next validation window. I froze the models before scoring the independent holdout.

| Holdout | Model | Observations | R² vs zero | Pearson IC | RMSE (bp) |
| --- | --- | ---: | ---: | ---: | ---: |
| 5 s | Ridge | 41,845 | 2.157% | 0.1583 | 3.5738 |
| 5 s | **Boosted trees** | 41,845 | **2.685%** | **0.1741** | **3.5641** |
| 30 s | **Ridge** | 41,745 | **0.304%** | **0.0740** | **8.9328** |
| 30 s | Boosted trees | 41,745 | −0.635% | 0.0460 | 8.9747 |

The model ranking changed with the horizon. Paired 15-minute block bootstrap intervals for tree R² minus ridge R² were [+0.00134, +0.00975] at five seconds and [−0.01578, −0.00440] at 30 seconds. Ridge beat trees at 30 seconds, but its own interval against a zero-return forecast included zero.

![Validation and holdout performance by horizon and model](figures/validation_vs_holdout.png)

See [performance by two-hour segment](figures/holdout_stability.png) and [hourly message rates](figures/feed_quality.png) for variation within the recording.

## Execution timing and adverse selection

When the aggressive trader followed the five-second forecast, the passive counterparty fared worse relative to the subsequent midpoint. At a simulated 100 ms delay, that gap averaged **1.07 bp** in the original evaluation and **1.43 bp** in the later window. It persisted when I compared buys and sells within the same forecast second. Public trades cannot establish which orders a particular market maker would have filled.

| Part of the same recording | Hours | Use |
| --- | ---: | --- |
| Development | 57.60 | Fit and validate the forecasting model |
| Original evaluation | 11.63 | Score the frozen model using the first holdout export |
| Later window | 4.77 | Apply the same model to the rest of the completed recording |

The original export ended at 07:25 UTC on December 7. I kept that cutoff so the original results remain comparable. The final recording continued until 12:11 UTC. The full connection log revealed five returns that crossed reconnects. The execution study reproduced all 41,845 original five-second forecasts and excluded those five returns from its revised scoring.

For orders that had to finish within five seconds, five equal slices cost slightly less on average than timing the order with the forecast. A separate simulation that crossed the spread to trade every eligible signal lost money in both periods before fees.

[Read the research note](execution_research/BTC_Execution_Research.pdf) · [Execution notebook](execution_research/execution_optimization.ipynb) · [Adverse selection notebook](execution_research/adverse_selection.ipynb) · [Replay methods](execution_research/METHODS.md)

## Conclusions

**Model choice depends on the forecast horizon.** Boosted trees reduced five-second RMSE from 3.5738 to 3.5641 bp. At 30 seconds, ridge had the smaller error, though its advantage over predicting zero remained uncertain.

**Update frequency matters when comparing feeds.** Refreshing spot quotes helped most under the observed arrival pattern. Balancing update opportunities reduced the estimated gain by 43%, so the result alone cannot establish that spot leads perpetual prices.

## Reproduce the research figures

The two forecasting notebooks include saved outputs for viewing on GitHub. To regenerate their figures, use Python 3.12 in a virtual environment and run these commands from the Bitcoin-Market-Microstructure folder. The [execution study](execution_research/#reproduce) includes separate instructions for its notebooks and replay.

```bash
python -m pip install -r research/requirements.txt
python -m jupyterlab research
```

Open [quote_refresh.ipynb](research/quote_refresh.ipynb) or [holdout.ipynb](research/holdout.ipynb) and run all cells. Each notebook reads [aggregate CSV tables](research/tables/) and regenerates three figures. The tables include estimates and confidence intervals from the original study. Refitting the original models or recomputing the bootstrap intervals requires the private event data and forecast records.

## Record live Kraken data

The [collector](collector/) connects to public WebSocket feeds without API keys. The following example checks all four feeds, records for three minutes and reports coverage and gaps.

```bash
python -m pip install -r collector/requirements.txt
python -m collector check --venue kraken
python -m collector record --venue kraken --out data --hours 0.05 --flush-seconds 20
python -m collector report --out data
```

Use a fresh output directory for each independent recording. The collector stores timestamps in microseconds and writes compressed Parquet files by stream, venue, symbol and UTC hour. The [offline tests](test_collector.py) exercise decoding, reconnects and file integrity with simulated messages. New recordings remain separate from the historical reports and synthetic example.

## Run the 72-hour synthetic example

Use Python 3.12 in a virtual environment. No API keys or downloads of market data are required.

```bash
python -m pip install -r requirements.txt
python -m unittest -v test_features
python demo.py
```

The demo generates a seeded random walk over 259,200 one-second decisions. It uses a chronological **60% / 20% / 20%** split.

| Period | Duration | Purpose |
| --- | ---: | --- |
| Training | 43 h 12 min | Fit both models |
| Validation | 14 h 24 min | Select the lower-RMSE model for each horizon |
| Test | 14 h 24 min | Score the selected model after refitting on the first 80% |

Training and validation exclude labels that reach the next period. The demo illustrates the workflow. The Kraken results above come from the original study, which used separate recorded data and a different validation schedule.

- [features.py](features.py) adapts the original feature and label code to in-memory batches. It uses local timestamps and sequence numbers to resolve ties, rejects stale quotes, deduplicates trades and excludes returns crossing connection gaps.
- [demo.py](demo.py) generates four streams, constructs six features and fits standardized ridge and histogram gradient boosting. The inputs are spot and perpetual queue imbalance, spot spread, log midpoint basis and two five-second signed volume imbalances.
- [test_features.py](test_features.py) checks receipt boundaries, duplicate trades, quote staleness, reconnections and label maturity.

