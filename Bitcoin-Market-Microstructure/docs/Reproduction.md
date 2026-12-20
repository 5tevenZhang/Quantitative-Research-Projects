# Offline replication

The distributed evidence has three layers. Public aggregate tables support all figures and notebook calculations. A synthetic two-session panel exercises causal joins, segmentation, purging and model fitting. The event-level analysis requires restricted data and trusted frozen estimators. No command on this page subscribes to a market.

## Clean environment

Run from the Bitcoin project directory. The reference Python version is 3.12. Install the pinned direct dependencies. PowerShell commands below also work with a project extracted from the public ZIP.

~~~powershell
py -3.12 -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install -r requirements.txt
& $py -m pip check
& $py src\demo.py
& $py src\notebooks.py
& $py src\report.py
& $py -m unittest discover -s tests -v
Push-Location collector
& $py -m unittest discover -s tests -v
Pop-Location
~~~

On Linux or macOS use the equivalent interpreter under .venv/bin. The notebook builder executes cells through in-process IPython, saves notebook outputs and regenerates all figures. To render only the figures run `python src/charts.py`. The PDF builder combines those plots with tables, interpretation and references specific to this study. Numerical text in the report is fixed to this analysis and must be reviewed if inputs change. Fonts or image encoders can change binary rendering on other platforms. Rebuild all notebooks together before comparing their embedded images. The recorded environment pins direct packages, without pinning every transitive dependency.

[Notebook 03](../notebooks/03_Return_Forecasting.ipynb) recalculates pooled moment estimates and uncertainty from 15-minute totals. [Notebook 04](../notebooks/04_Cross_Exchange_Price_Discovery.ipynb) reconstructs the Holm adjustment. The other notebooks inspect exclusion counts, correlation and ablation, empirical crossings, trading costs and markouts. None fits the published empirical models from aggregates. Rank correlations, case membership, fits and event-level bootstrap draws require underlying records.

## Private replay of the fixed recordings

Use the exact two ordered depth ZIPs containing hour-partitioned Parquet files, the closed four-stream Kraken archive including its connection journal, and the trusted frozen submission archive with holdout manifest, estimators and holdout predictions. The names here are local aliases. Do not commit the inputs or work directory. The code checks the estimator digest before deserialization. Never substitute an untrusted serialized model.

~~~powershell
$in = Join-Path $HOME "btc-private\inputs"
$work = Join-Path $HOME "btc-private\offline-work"
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py src\replay.py --original "$in\kraken.zip" --frozen "$in\frozen.zip" --part1 "$in\depth-1.zip" --part2 "$in\depth-2.zip" --cache $work --resume
if ($LASTEXITCODE -ne 0) { throw "Offline replay stopped" }
~~~

On interruption, repeat the same command. The 23-stage ledger pins source digests and computation modules. A stage is marked complete only after success. Keep the cache intact. Use a new empty work folder after any source, input or environment change or suspected corruption. Check the working volume has space for the extracted column caches. Keep assertions enabled. The runner limits worker threads for consistency.

The private runner builds a fresh aggregate export under `offline-work/aggregates`. The following command compares it with the distributed study. Small floating-point changes between platforms can require tolerance-based comparison even with identical settings.

~~~powershell
& $py src\validate.py --compare "$work\aggregates"
~~~

If the matching recorder metadata becomes available, run the optional independent check on the folder holding run.json and parts.jsonl.

~~~powershell
$env:BTC_TABLES = Join-Path $work "tables"
& $py src\pages.py --compare "$in\recorder-metadata"
Remove-Item Env:BTC_TABLES
~~~

## Evidence map

| Evidence | Source and replication boundary |
|---|---|
| [Quality](../results/quality/) | integrity, pages, checksum, extract, audit, grid, summaries and pooling. Full inventories and incident logs stay private. |
| [Forecasting](../results/forecasting/) | ticker, baseline, transfer, pooling, features, train, regimes and inference. Model verification uses A1 scores. The Pt ticker pool and the book transfer have distinct targets. |
| [Cross-exchange](../results/cross_exchange/) | latency, controls and stress. Matched delay fits, OLS timing, alternative clocks and interfaces. |
| [Decay](../results/signal_decay/) | decay, diagnostics and summaries. Both grids, censoring and regime-specific estimates. |
| [Execution](../results/execution/) | execution, selection and controls. Conditional or incomplete samples remain labelled. |
| [Kraken design tables](../results/kraken/) | Preserved aggregate evidence for A. Quote refresh, sealed scoring, fold diagnostics, calibration, ticker-only horizon studies, decay and execution use their design-specific masks. These tables are separate from the private runner’s export. |

The original development, quote-refresh and ticker execution implementations are linked in the [archive](../archive/Kraken_74h/). A-specific decay and regime tables are supplied as aggregate evidence. The present implementation reproduces the frozen scoring directly and recomputes the comparable pool. It does not refit the sealed estimators or reconstruct every A-specific sensitivity.

## Adding a session

The replication runner deliberately checks the fixed recording identities and dimensions. For independent recordings, preserve the recorder’s native verification and provide one row per valid book state using [sessions.py](../src/sessions.py). Partition by session, segment, venue and instrument. Select the horizon, step, maximum receipt age and lookback explicitly. For multi-market depth, rebuild each run’s grid in its own monotonic coordinates, adapting the study-specific horizon and segment limits before fitting. Do not bypass the fixed study checks. Freeze configurations and keep event records and prediction caches private. Publish only reviewed summary tables associated with a defined evaluation window.
