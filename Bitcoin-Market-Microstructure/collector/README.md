# Multi-exchange recorder

The public-feed collector uses the BTC Collector 2.0.3 implementation. It subscribes to Kraken BTC/USD, Kraken PF_XBTUSD and Coinbase BTC-USD. It does not place orders. Both perpetual connections describe one instrument. Use the unified path for the primary analysis and the legacy path for sensitivity checks, where available.

## Offline setup

From the Bitcoin project root in PowerShell, use the main research environment or install only the recorder dependencies.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r collector\requirements.txt
Push-Location collector
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
..\.venv\Scripts\python.exe collect.py --help
Pop-Location
~~~

Tests with sockets use local fixtures. The offline research workflow never invokes a public subscription.

## Manual operation

Only the operator should start the following network commands. Check system clock synchronization, storage headroom, VPN routing, network stability and available instruments first. Choose a private write destination outside the checkout.

~~~powershell
$python = ".\.venv\Scripts\python.exe"
$dest = Join-Path $HOME "btc-private"
& $python collector\collect.py check --seconds 90 --depth 25 --perp both --out "$dest\checks"
& $python collector\collect.py record --hours 24 --depth 25 --perp both --min-free-gb 5 --out "$dest\captures"
~~~

The duration is an example. Each invocation creates a distinct run. If a feed is unavailable, record the change in protocol before selecting unified mode. A quiet trade feed can fail a short preflight. Investigate gaps, checksum failures or clock warnings before longer runs. High round-trip time limits absolute age comparisons. Use Ctrl+C for an orderly stop. Never join separate runs across downtime. Optional `--raw` retains accepted market frames at an additional storage cost.

~~~powershell
& $python collector\collect.py report --out "$dest\captures"
& $python collector\collect.py verify --out "$dest\captures"
~~~

Pass an exact run folder to select a particular recording. Verify the closing status, run.json, parts.jsonl, sealed parts and any warnings. Retain the entire directory privately. See [feed and field conventions](DATA.md) and the [data audit](../docs/Data_Quality.md).
