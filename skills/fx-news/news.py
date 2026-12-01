"""
fx-news / news.py
=================
News monitor for XAUUSD and BTCUSD.
Sources: Yahoo Finance RSS, ForexFactory economic calendar RSS, Yahoo chart API.

Usage
-----
  py -3.12 skills/fx-news/news.py [--symbols XAUUSD BTCUSD] [--hours 12]
                                   [--all] [--no-calendar] [--json]

Dependencies: standard library + requests (optional, falls back to urllib)
"""

import argparse
import json
import os
import sys
import re
import xml.etree.ElementTree as ET
import urllib.request
import urllib.error
from datetime import date, datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── paths ─────────────────────────────────────────────────────────────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_HERE, "..", ".."))
TRADER_DIR  = os.path.join(_ROOT, "trader")
STATE_DIR   = os.path.join(TRADER_DIR, "state")
NEWS_STATE  = os.path.join(STATE_DIR, "news.json")


def _ensure_dirs():
    os.makedirs(STATE_DIR, exist_ok=True)
    os.makedirs(TRADER_DIR, exist_ok=True)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def _save_json(path, data):
    _ensure_dirs()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


# ── HTTP helper ────────────────────────────────────────────────────────────────
def _http_get(url: str, timeout: int = 15) -> bytes:
    """Fetch URL. Tries requests first, then urllib."""
    try:
        import requests  # type: ignore
        r = requests.get(url, timeout=timeout,
                         headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        return r.content
    except ImportError:
        pass
    except Exception as e:
        raise RuntimeError(f"requests failed: {e}") from e

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception as e:
        raise RuntimeError(f"urllib failed: {e}") from e


# ── Yahoo ticker mapping ───────────────────────────────────────────────────────
_SYMBOL_TO_YAHOO = {
    "XAUUSD": "GC=F",
    "BTCUSD": "BTC-USD",
}
_SYMBOL_TO_RSS_TICKER = {
    "XAUUSD": "GC%3DF",      # URL-encoded GC=F
    "BTCUSD": "BTC-USD",
}


# ── tagging rules ─────────────────────────────────────────────────────────────
def _tag_headline(title: str, source: str, symbol: str) -> list:
    t = title.lower()
    tags = []
    if any(w in t for w in ["nfp", "non-farm", "payroll", "cpi", "inflation",
                              "gdp", "pce", "jobs", "unemployment", "fed", "fomc",
                              "powell", "rate", "interest", "dollar", "dxy"]):
        tags.append("macro")
    if any(w in t for w in ["fed", "fomc", "powell", "rate cut", "rate hike", "tapering"]):
        tags.append("fed")
    if any(w in t for w in ["bitcoin", "btc", "crypto", "ethereum", "blockchain",
                              "coinbase", "binance", "sec crypto", "etf bitcoin"]):
        tags.append("crypto")
    if any(w in t for w in ["earnings", "revenue", "profit", "eps", "quarterly"]):
        tags.append("earnings")
    if any(w in t for w in ["war", "conflict", "sanctions", "geopolit", "risk",
                              "safe haven", "gold demand", "central bank", "reserve"]):
        tags.append("risk")
    if source == "ForexFactory":
        tags.append("calendar")
    if not tags:
        if "xauusd" in symbol.lower() or "gold" in t or "xau" in t:
            tags.append("macro")
        elif "btcusd" in symbol.lower():
            tags.append("crypto")
    return tags


# ── Yahoo Finance RSS ─────────────────────────────────────────────────────────
def _fetch_yahoo_rss(symbol: str, hours: int) -> list:
    """Return list of news items from Yahoo Finance RSS."""
    yticker = _SYMBOL_TO_RSS_TICKER.get(symbol.upper(), symbol)
    url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={yticker}&region=US&lang=en-US"
    items = []
    try:
        raw = _http_get(url)
        root = ET.fromstring(raw)
    except Exception as e:
        print(f"  ⚠ Yahoo RSS fetch failed for {symbol}: {e}", file=sys.stderr)
        return items

    ns = {"media": "http://search.yahoo.com/mrss/"}
    cutoff = _now_utc() - timedelta(hours=hours)

    for item in root.findall(".//item"):
        title_el = item.find("title")
        link_el  = item.find("link")
        pub_el   = item.find("pubDate")
        title    = title_el.text.strip() if title_el is not None and title_el.text else ""
        link     = link_el.text.strip()  if link_el  is not None and link_el.text  else ""
        pub_raw  = pub_el.text.strip()   if pub_el   is not None and pub_el.text   else ""

        pub_dt = None
        if pub_raw:
            try:
                pub_dt = parsedate_to_datetime(pub_raw)
                if pub_dt.tzinfo is None:
                    pub_dt = pub_dt.replace(tzinfo=timezone.utc)
            except Exception:
                pub_dt = None

        if pub_dt and pub_dt < cutoff:
            continue

        items.append({
            "id":      f"yahoo-{symbol}-{hash(title) & 0xFFFFFF:06x}",
            "symbol":  symbol,
            "source":  "Yahoo Finance",
            "title":   title,
            "url":     link,
            "pub_dt":  pub_dt,
            "tags":    _tag_headline(title, "Yahoo Finance", symbol),
        })
    return items


# ── ForexFactory RSS ──────────────────────────────────────────────────────────
_FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"

_HIGH_IMPACT_USD = ["non-farm", "nfp", "cpi", "fomc", "fed", "gdp", "pce",
                    "unemployment", "retail sales", "ism"]
_CRYPTO_KEYWORDS = ["bitcoin", "btc", "crypto", "blockchain", "coinbase"]

def _parse_ff_datetime(date_str: str, time_str: str) -> datetime | None:
    """Parse ForexFactory date/time strings to UTC datetime."""
    # date_str like "11-06-2026", time_str like "8:30am"
    try:
        dt_str = f"{date_str} {time_str}"
        dt = datetime.strptime(dt_str, "%m-%d-%Y %I:%M%p")
        # ForexFactory times are US Eastern — approximate as UTC-5 (EST, ignore DST)
        dt = dt.replace(tzinfo=timezone(timedelta(hours=-5)))
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _parse_impact(impact_str: str) -> str:
    """Map ForexFactory impact level string to star rating."""
    s = impact_str.strip().lower() if impact_str else ""
    if "high" in s or "3" in s:
        return "★★★"
    if "medium" in s or "2" in s:
        return "★★"
    if "low" in s or "1" in s:
        return "★"
    return s


def _fetch_forexfactory(symbols: list, hours_look_ahead: int = 96) -> list:
    """Return upcoming high-impact calendar events relevant to given symbols."""
    items = []
    try:
        raw = _http_get(_FF_URL)
        root = ET.fromstring(raw)
    except Exception as e:
        print(f"  ⚠ ForexFactory fetch failed: {e}", file=sys.stderr)
        return items

    now    = _now_utc()
    cutoff = now + timedelta(hours=hours_look_ahead)  # look 4 days ahead

    want_gold  = any(s.upper() in ("XAUUSD",) for s in symbols)
    want_btc   = any(s.upper() in ("BTCUSD",) for s in symbols)

    for event in root.findall(".//event"):
        title_el    = event.find("title")
        country_el  = event.find("country")
        date_el     = event.find("date")
        time_el     = event.find("time")
        impact_el   = event.find("impact")

        title   = title_el.text.strip()   if title_el   is not None and title_el.text   else ""
        country = country_el.text.strip() if country_el is not None and country_el.text else ""
        date_s  = date_el.text.strip()    if date_el    is not None and date_el.text    else ""
        time_s  = time_el.text.strip()    if time_el    is not None and time_el.text    else ""
        impact  = impact_el.text.strip()  if impact_el  is not None and impact_el.text  else ""

        stars  = _parse_impact(impact)
        t_low  = title.lower()
        c_low  = country.lower()

        # Gold: USD high-impact events (NFP, CPI, FOMC…)
        relevant_to_gold = (
            want_gold
            and ("usd" in c_low or "united states" in c_low or country == "USD")
            and stars == "★★★"
            and any(kw in t_low for kw in _HIGH_IMPACT_USD)
        )
        # BTC: crypto-specific events
        relevant_to_btc = (
            want_btc
            and any(kw in t_low for kw in _CRYPTO_KEYWORDS)
        )

        if not (relevant_to_gold or relevant_to_btc):
            continue

        event_dt = _parse_ff_datetime(date_s, time_s)
        if event_dt is None:
            continue
        if event_dt < now - timedelta(hours=1):
            continue  # past event
        if event_dt > cutoff:
            continue

        sym = "XAUUSD" if relevant_to_gold else "BTCUSD"
        items.append({
            "id":     f"ff-{hash(title+date_s) & 0xFFFFFF:06x}",
            "symbol": sym,
            "source": "ForexFactory",
            "title":  f"{title} ({country})",
            "url":    "https://www.forexfactory.com/calendar",
            "pub_dt": event_dt,
            "stars":  stars,
            "tags":   _tag_headline(title, "ForexFactory", sym),
            "country": country,
        })
    return items


# ── Yahoo chart: price vs prev close ─────────────────────────────────────────
def _fetch_price_info(symbols: list) -> dict:
    """Return dict {symbol: {"price": X, "prev": Y, "pct": Z}} for each symbol."""
    result = {}
    for sym in symbols:
        yticker = _SYMBOL_TO_YAHOO.get(sym.upper(), sym)
        url = f"https://query2.finance.yahoo.com/v8/finance/chart/{yticker}?interval=1d&range=2d"
        try:
            raw = _http_get(url)
            data = json.loads(raw)
            meta = data["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice") or meta.get("previousClose", 0)
            prev  = meta.get("chartPreviousClose") or meta.get("previousClose", price)
            pct   = (price - prev) / prev * 100 if prev else 0
            result[sym] = {"price": price, "prev": prev, "pct": pct}
        except Exception as e:
            print(f"  ⚠ price fetch failed for {sym}: {e}", file=sys.stderr)
    return result


# ── seen-item tracking ────────────────────────────────────────────────────────
def _load_seen() -> dict:
    return _load_json(NEWS_STATE, {"seen": {}, "last_updated": ""})


def _save_seen(state: dict):
    _save_json(NEWS_STATE, state)


def _is_new(item_id: str, state: dict) -> bool:
    return item_id not in state.get("seen", {})


def _mark_seen(item_id: str, state: dict):
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    seen = state.setdefault("seen", {})
    seen[item_id] = _now_utc().isoformat()
    # Prune old entries
    state["seen"] = {k: v for k, v in seen.items() if v >= cutoff_date}
    state["last_updated"] = _now_utc().isoformat()


# ── high-impact warning ───────────────────────────────────────────────────────
def _check_imminent_high_impact(ff_items: list) -> list:
    """Return items that are within 4 hours from now."""
    now = _now_utc()
    imminent = []
    for item in ff_items:
        dt = item.get("pub_dt")
        if dt and isinstance(dt, datetime):
            diff = dt - now
            hours = diff.total_seconds() / 3600
            if 0 <= hours <= 4:
                item["hours_away"] = hours
                imminent.append(item)
    return imminent


# ── format & print ────────────────────────────────────────────────────────────
_ET_OFFSET = timedelta(hours=-5)  # approximate ET (EST)

def _fmt_dt(dt: datetime) -> str:
    if dt is None:
        return "?"
    et = dt.astimezone(timezone(timedelta(hours=-5)))
    return et.strftime("%Y-%m-%d %H:%M ET")


def _print_item(item: dict, is_calendar: bool = False):
    title  = item.get("title", "")
    source = item.get("source", "")
    symbol = item.get("symbol", "")
    url    = item.get("url", "")
    tags   = item.get("tags", [])
    stars  = item.get("stars", "")
    dt     = item.get("pub_dt")
    dt_str = _fmt_dt(dt)

    star_str = f"  [{stars}]" if stars else ""

    print(f"  {dt_str}  {symbol}  {source}  {title}")
    tag_str = "  ".join(tags)
    print(f"      tags: {tag_str}{star_str}  {url}")
    print()


def _print_moving_banner(sym: str, info: dict):
    price = info.get("price", 0)
    prev  = info.get("prev", 0)
    pct   = info.get("pct", 0)
    sign  = "+" if pct >= 0 else ""
    print(f"{sym}  {price:.2f}  {sign}{pct:.2f}% vs prev close {prev:.2f}")
    if abs(pct) >= 1.0:
        print(f"  ⚡ MOVING {sign}{pct:.2f}%")
    print()


# ── main ──────────────────────────────────────────────────────────────────────
def main():
    _ensure_dirs()
    parser = argparse.ArgumentParser(
        description="fx-news: news monitor for XAUUSD and BTCUSD",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--symbols",      nargs="+", default=["XAUUSD", "BTCUSD"],
                        metavar="SYM",    help="Symbols to watch (default: XAUUSD BTCUSD)")
    parser.add_argument("--hours",        type=int,  default=12,
                        help="Look back N hours for Yahoo RSS items (default: 12)")
    parser.add_argument("--all",          action="store_true",
                        help="Show already-seen items too")
    parser.add_argument("--no-calendar",  action="store_true",
                        help="Skip ForexFactory calendar")
    parser.add_argument("--json",         action="store_true",
                        help="Output raw JSON instead of formatted text")
    args = parser.parse_args()

    symbols = [s.upper() for s in args.symbols]

    # ── price info ────────────────────────────────────────────────────────────
    price_info = _fetch_price_info(symbols)

    # ── gather news ───────────────────────────────────────────────────────────
    all_items = []
    for sym in symbols:
        all_items += _fetch_yahoo_rss(sym, args.hours)

    ff_items = []
    if not args.no_calendar:
        ff_items = _fetch_forexfactory(symbols, hours_look_ahead=96)
        all_items += ff_items

    # Sort newest first
    def _sort_key(item):
        dt = item.get("pub_dt")
        if dt is None:
            return datetime.min.replace(tzinfo=timezone.utc)
        return dt

    all_items.sort(key=_sort_key, reverse=True)

    # ── seen filtering ────────────────────────────────────────────────────────
    state = _load_seen()
    new_items  = []
    seen_items = []
    for item in all_items:
        if _is_new(item["id"], state):
            new_items.append(item)
        else:
            seen_items.append(item)

    display_items = all_items if args.all else new_items

    # Mark everything as seen
    for item in new_items:
        _mark_seen(item["id"], state)
    _save_seen(state)

    # ── JSON output ───────────────────────────────────────────────────────────
    if args.json:
        out = []
        for item in display_items:
            d = dict(item)
            if d.get("pub_dt"):
                d["pub_dt"] = d["pub_dt"].isoformat()
            out.append(d)
        print(json.dumps(out, indent=2))
        return

    # ── header: price banners ─────────────────────────────────────────────────
    for sym in symbols:
        if sym in price_info:
            _print_moving_banner(sym, price_info[sym])

    # ── imminent high-impact warnings ─────────────────────────────────────────
    imminent = _check_imminent_high_impact(ff_items)
    for item in imminent:
        h = item.get("hours_away", 0)
        title = item.get("title", "")
        dt    = item.get("pub_dt")
        dt_str = dt.strftime("%Y-%m-%d %H:%M UTC") if dt else "?"
        print(f"⚠️  HIGH IMPACT USD EVENT IN {h:.1f}h — gold may spike. Consider waiting.")
        print(f"   {title}  @  {dt_str}")
        print()

    # ── news items ────────────────────────────────────────────────────────────
    if not display_items:
        if args.all:
            print("No news items found.")
        else:
            print("No new items since last check.")
        return

    label = "All items" if args.all else f"{len(new_items)} new item(s)"
    print(f"{label} in the last {args.hours}h:\n")

    # Print calendar events first (they're forward-looking), then news
    cal_items  = [i for i in display_items if i.get("source") == "ForexFactory"]
    news_items = [i for i in display_items if i.get("source") != "ForexFactory"]

    if cal_items:
        print("── Economic Calendar (ForexFactory) ──")
        for item in cal_items:
            dt  = item.get("pub_dt")
            dtstr = dt.strftime("%Y-%m-%d %H:%M UTC") if dt else "?"
            stars = item.get("stars", "")
            title = item.get("title", "")
            sym   = item.get("symbol", "")
            tags  = "  ".join(item.get("tags", []))
            now_  = _now_utc()
            if dt and dt > now_:
                diff  = dt - now_
                days  = diff.days
                hours = int(diff.total_seconds() // 3600)
                when  = f"in {days}d {hours % 24}h" if days > 0 else f"in {hours}h"
            else:
                when = "PAST"
            print(f"  ⚠️  HIGH IMPACT: {title} on {dtstr} ({when})")
            print(f"      tags: {tags} [{stars}]")
            print()

    if news_items:
        print("── Headlines ──")
        for item in news_items:
            _print_item(item)

    # ── summary line ─────────────────────────────────────────────────────────
    if not args.all and seen_items:
        print(f"  ({len(seen_items)} older items already seen — use --all to show them)")


if __name__ == "__main__":
    main()
