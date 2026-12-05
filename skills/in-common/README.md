# in-common

Shared code for the Indian-market `in-*` skills. This folder is not a skill itself.

`nse.py` holds the paths (trader/india/), config defaults, IST and NSE session
rules, Yahoo Finance bar fetching, and the opening-range-breakout logic.

Pipeline: in-scanner -> in-entry -> in-exit -> in-budget -> in-risk -> in-broker.

Set `SM_INDIA_DIR` to another folder to run the whole pipeline against a
sandbox copy of the state. This is useful for replays with `--now`.
