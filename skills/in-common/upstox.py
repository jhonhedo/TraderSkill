"""
in-common/upstox.py
-------------------
Upstox candle data for the in-* skills. Uses Upstox's public v3 candle
endpoints, which need no API key or login:

  intraday   /v3/historical-candle/intraday/{key}/minutes/{n}       today
  history    /v3/historical-candle/{key}/minutes/{n}/{to}/{from}    from Jan 2022,
             at most about one calendar month per request

Instrument keys: "NSE_INDEX|Nifty 50", "NSE_INDEX|Nifty Bank".
Bars come back in the same shape as nse.fetch_bars: {t, dt (IST), o, h, l, c, v}.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

BASE = "https://api.upstox.com"
IST = timezone(timedelta(hours=5, minutes=30))
FIRST_DAY = date(2022, 1, 1)


def _get(path: str) -> list:
    req = urllib.request.Request(BASE + path, headers={"Accept": "application/json",
                                                       "User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read()[:200].decode("utf-8", "replace")
        raise RuntimeError(f"Upstox HTTP {e.code}: {body}") from None
    if data.get("status") != "success":
        raise RuntimeError(f"Upstox error: {str(data)[:200]}")
    return (data.get("data") or {}).get("candles") or []


def _bars(candles: list) -> list[dict]:
    out = []
    for c in candles:  # [ts, open, high, low, close, volume, oi], newest first
        dt = datetime.fromisoformat(c[0]).astimezone(IST)
        out.append({"t": int(dt.timestamp()), "dt": dt, "o": float(c[1]), "h": float(c[2]),
                    "l": float(c[3]), "c": float(c[4]), "v": c[5] or 0})
    out.sort(key=lambda b: b["t"])
    return out


def _key(instrument: str) -> str:
    return urllib.parse.quote(instrument, safe="")


def intraday(instrument: str, minutes: int = 5) -> list[dict]:
    """Today's bars so far (empty before the open and on holidays)."""
    return _bars(_get(f"/v3/historical-candle/intraday/{_key(instrument)}/minutes/{minutes}"))


def history(instrument: str, start: date, end: date, minutes: int = 5,
            pause: float = 0.3) -> list[dict]:
    """Completed sessions between start and end (inclusive), month by month."""
    start = max(start, FIRST_DAY)
    bars: list[dict] = []
    cur = start
    while cur <= end:
        nxt = (cur.replace(day=1) + timedelta(days=32)).replace(day=1)  # first of next month
        stop = min(nxt - timedelta(days=1), end)
        bars += _bars(_get(f"/v3/historical-candle/{_key(instrument)}/minutes/{minutes}/"
                           f"{stop.isoformat()}/{cur.isoformat()}"))
        cur = nxt
        time.sleep(pause)
    seen, out = set(), []
    for b in bars:
        if b["t"] not in seen:
            seen.add(b["t"])
            out.append(b)
    return sorted(out, key=lambda b: b["t"])


def recent(instrument: str, minutes: int = 5, days: int = 7) -> list[dict]:
    """The last `days` calendar days plus today, oldest first."""
    today = datetime.now(IST).date()
    past = history(instrument, today - timedelta(days=days), today - timedelta(days=1), minutes, pause=0)
    live = intraday(instrument, minutes)
    merged = {b["t"]: b for b in past + live}
    return [merged[t] for t in sorted(merged)]
