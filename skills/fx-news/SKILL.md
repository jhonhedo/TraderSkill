---
name: fx-news
description: >-
  News Monitor for XAUUSD (Gold) and BTCUSD (Bitcoin).
  Monitors live headlines from Yahoo Finance RSS (GC=F, BTC-USD) and economic
  catalysts from ForexFactory. Detects % moves, tags catalysts ([macro], [fed],
  [crypto], [risk]), and alerts if a high-impact USD or crypto event is nearby.
  Use when the user says "any news on gold", "why is gold moving", "bitcoin news",
  "morning briefing XAUUSD", "monitor gold news", or after fx-scanner.
argument-hint: "[--symbols XAUUSD BTCUSD] [--hours 12] [--all]"
---

# fx-news

News and catalyst monitor for XAUUSD and BTCUSD.
Fetches breaking commodity and crypto headlines alongside ForexFactory economic events.

```bash
py -3.12 "${SKILL_DIR}/news.py"                                # check latest headlines (last 12h)
py -3.12 "${SKILL_DIR}/news.py" --symbols XAUUSD --hours 24    # 24h gold news
py -3.12 "${SKILL_DIR}/news.py" --all                          # show all items including seen
py -3.12 "${SKILL_DIR}/news.py" --json
```

## What it tracks
- **Gold**: Yahoo Finance headline RSS for `GC=F`, high-impact USD events, Fed speakers, DXY momentum.
- **Bitcoin**: Yahoo Finance headline RSS for `BTC-USD`, regulatory updates, ETF inflows.
- Flags **MOVING** when a symbol moves >1.0% from previous close.
