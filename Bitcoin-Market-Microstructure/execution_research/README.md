# Bitcoin execution timing and adverse selection

**Steven Zhang · Kraken BTC/USD · December 2026**

When a five-second forecast points up, how expensive is it to offer liquidity to an aggressive buyer? Does the same forecast help an investor who must trade within five seconds?

In this recording, the passive side of a trade fared worse when the aggressive order followed the predicted direction. The distinction survived both a later time window and a comparison restricted to seconds with trades on both sides. An order-timing rule saved a small amount relative to immediate execution, but five equal time slices were at least as good on average. Crossing the spread twice to trade the signal lost money.

[Research report (PDF)](BTC_Execution_Research.pdf) · [Execution notebook](execution_optimization.ipynb) · [Adverse selection notebook](adverse_selection.ipynb) · [Model and replay assumptions](METHODS.md) · [CSV results](results/)

## Why the evaluation has two windows

The model used the first 57.6 hours for development. The original holdout export contained 11.63 hours of the planned 14.4 hours. The completed 74-hour recording added the remaining 2.77 hours and another two hours beyond the original plan. I kept the first cutoff to compare the published evaluation with the following 4.77 hours using the same model. Both windows belong to the same recording and may share market conditions.

## 1. The vulnerable side of the book

“Aligned” means a buyer initiated the trade during a positive forecast or a seller initiated it during a negative one. A passive seller benefits if the midpoint subsequently falls below the sale price. For a passive buyer, the direction is reversed. The table shows these five-second price differences in basis points before fees at a simulated 100 ms delay.

| Public spot trades | Original evaluation | Later recording |
|---|---:|---:|
| Scored trades | 79,272 | 31,549 |
| Mean passive markout when aligned | −1.051 | −1.234 |
| Mean passive markout when opposed | +0.019 | +0.197 |
| Aligned minus opposed | **−1.070** | **−1.431** |
| Paired 95% block interval | [−1.481, −0.714] | [−1.970, −0.987] |
| Same comparison within matched seconds | −1.053 | −1.525 |

![Estimated difference in five-second passive outcomes by side, with paired 95% intervals](figures/passive_gap.png)

These trade prices identify a risk to study. They do not identify which prints a hypothetical order would have captured. The stronger absolute forecast filter actually reversed sign across samples. Withdrawing every quote above a cutoff would require evidence on foregone fills, queue priority and inventory costs.

## 2. Timing a required order

At each ten-second grid point, evaluate buying 0.001 BTC and selling the same amount as separate alternatives. Execute now if waiting is predicted to hurt, otherwise release four seconds later. Apply 100 ms of simulated delay. Include 5 bp per side and price any unobserved residual 2 bp worse than the best quote.

| Average cost per parent order, bp | Original | Later |
|---|---:|---:|
| Immediate | 5.571 | 5.536 |
| Randomly selected second | 5.555 | 5.573 |
| Forecast timing | 5.446 | 5.486 |
| Five equal slices (TWAP) | **5.431** | **5.417** |

![Paired savings of the forecast rule against three execution schedules](figures/order_savings.png)

The rule saved 0.124 bp relative to immediate execution in the original period, with a 95% interval of 0.072 to 0.180 bp. The later estimate fell to 0.051 bp and its interval included zero. When the extra cost on undisplayed quantity rose to 10 bp, the rule cost more than immediate execution in both periods. The data contain the best bid and ask only, so the price of deeper liquidity remains unknown.

## 3. Trading the signal outright

![Decline in strong-signal returns when both ends of a five-second window are delayed](figures/latency.png)

At a 100 ms delay, strong signals averaged a favorable 1.181 bp midpoint move in the original evaluation. Crossing at the displayed prices reduced the estimate to 0.409 bp before fees. Just 573 of 2,088 windows displayed 0.001 BTC on both legs. That subset is a diagnostic because exit size is unknown at entry.

In the separate non-overlapping simulation, the strategy took 2,949 round trips across all signal strengths in the first window and 1,261 in the later window. Each trade was 0.001 BTC. It lost $8.68 and $4.28 before fees, respectively. At 5 bp per side the losses reached $147.04 and $64.80. The fee assumption is an illustrative high-volume scenario. Actual costs depend on the account and venue.

![Cumulative incremental dollar P&L under zero and five basis point fee scenarios](figures/directional.png)

## Reproduce

Use Python 3.12. The two notebooks and figures work with the bundled aggregate tables. Run these commands from this folder in a virtual environment.

```bash
python -m pip install -r requirements.txt
python -m unittest -v test_execution
python charts.py
```

For interactive notebooks, install JupyterLab into the same environment and run `python -m jupyterlab`. Both notebooks include saved outputs for reading without a kernel.

To rebuild all tables from the original unmodified recording, pass its ZIP path in quotes. The script never connects to an exchange. It stores local Parquet intermediates in an ignored cache and overwrites the aggregate results and charts in this directory.

```bash
python run.py "/path/to/kraken-recording.zip"
python -m unittest -v test_execution
```

Reconstruction requires the private capture with its connection log. The package excludes raw messages and individual forecasts. The script fits the original six-feature model only on the first 57.6 hours. It checks the exact prediction digest for the 41,845 previously scored five-second decisions. If the check fails, verify the recording and numerical environment before interpreting the tables.

## Scope

These analyses are exploratory. The later window extends the same recording by about 4 hours and 46 minutes. Neither window establishes performance across weeks, exchange venues or volatility regimes. Simulated delays index quotes on the recorder clock. An order sent to a matching engine could face a different book.
