# in-common

Shared code for the Indian-market `in-*` skills. This folder is not a skill itself.

`nse.py` holds the paths (trader/india/), config defaults, IST and NSE session
rules, bar fetching (Upstox first, Yahoo as fallback; set `data_source` in config), and the opening-range-breakout logic.

`upstox.py` reads Upstox's public v3 candle endpoints: today's bars and history
from January 2022. No API key or login is needed.

Pipeline: in-scanner -> in-entry -> in-exit -> in-budget -> in-risk -> in-broker.

Set `SM_INDIA_DIR` to another folder to run the whole pipeline against a
sandbox copy of the state. This is useful for replays with `--now`.
