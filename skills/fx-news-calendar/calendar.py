#!/usr/bin/env python3
"""
fx-news-calendar — Economic Calendar & High-Impact Event Monitor for Gold & BTC
Reads ForexFactory economic calendar feed and flags upcoming catalysts that affect XAUUSD and BTCUSD.

Usage:
    py -3.12 calendar.py [options]
    py -3.12 calendar.py --hours-ahead 4
    py -3.12 calendar.py --symbol XAUUSD
    py -3.12 calendar.py --json
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FF_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"

HIGH_IMPACT_KEYWORDS_XAU = [
    "non-farm", "nfp", "cpi", "pce", "fomc", "fed", "interest rate",
    "powell", "gdp", "unemployment", "retail sales", "ppi", "ism"
]

HIGH_IMPACT_KEYWORDS_BTC = [
    "bitcoin", "crypto", "sec", "etf", "digital asset", "binance",
    "coinbase", "tether", "cpi", "fomc", "fed"
]


def fetch_calendar_xml(cache_path: Path | None = None) -> str | None:
    """Fetch calendar XML from ForexFactory, caching locally."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
    }
    req = urllib.request.Request(FF_CALENDAR_URL, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            content = resp.read().decode("utf-8", errors="replace")
            if cache_path:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(content, encoding="utf-8")
            return content
    except Exception as e:
        # Try local cache if available
        if cache_path and cache_path.exists():
            return cache_path.read_text(encoding="utf-8")
        return None


def parse_events(xml_text: str, now_utc: _dt.datetime) -> list[dict]:
    events = []
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return events

    for item in root.findall(".//event"):
        title = (item.findtext("title") or "").strip()
        country = (item.findtext("country") or "").strip().upper()
        date_str = (item.findtext("date") or "").strip()  # e.g. "11-02-2026" or "Nov 2, 2026"
        time_str = (item.findtext("time") or "").strip()  # e.g. "8:30am", "Tentative", "All Day"
        impact = (item.findtext("impact") or "").strip()  # e.g. "High", "Medium", "Low", "Holiday"
        forecast = (item.findtext("forecast") or "").strip()
        previous = (item.findtext("previous") or "").strip()

        # Parse event datetime in UTC
        event_dt = None
        # Format MM-DD-YYYY
        match_date = re.match(r"(\d{2})-(\d{2})-(\d{4})", date_str)
        if match_date:
            m, d, y = int(match_date.group(1)), int(match_date.group(2)), int(match_date.group(3))
            # match time
            match_time = re.match(r"(\d{1,2}):(\d{2})(am|pm)", time_str.lower())
            if match_time:
                hh, mm, ampm = int(match_time.group(1)), int(match_time.group(2)), match_time.group(3)
                if ampm == "pm" and hh < 12:
                    hh += 12
                elif ampm == "am" and hh == 12:
                    hh = 0
                # FF calendar is in Eastern Time (ET) by default, convert ET to UTC (+5h in winter, +4h in summer)
                # Nov 2 is Eastern Standard Time (+5h to UTC)
                try:
                    et_dt = _dt.datetime(y, m, d, hh, mm)
                    event_dt = et_dt + _dt.timedelta(hours=5)
                except ValueError:
                    pass

        events.append({
            "title": title,
            "country": country,
            "date": date_str,
            "time": time_str,
            "impact": impact,
            "forecast": forecast,
            "previous": previous,
            "datetime_utc": event_dt.isoformat() + "Z" if event_dt else None,
            "dt_obj": event_dt,
        })

    return events


def filter_for_symbol(events: list[dict], symbol: str, now_utc: _dt.datetime, hours_ahead: float) -> list[dict]:
    relevant = []
    kw_list = HIGH_IMPACT_KEYWORDS_XAU if symbol == "XAUUSD" else HIGH_IMPACT_KEYWORDS_BTC

    for e in events:
        title_lower = e["title"].lower()
        country = e["country"]
        impact = e["impact"].lower()

        # Is it relevant?
        is_relevant = False
        if symbol == "XAUUSD":
            if country == "USD" and (impact == "high" or any(kw in title_lower for kw in kw_list)):
                is_relevant = True
        elif symbol == "BTCUSD":
            if any(kw in title_lower for kw in kw_list) or (country == "USD" and impact == "high"):
                is_relevant = True

        if not is_relevant:
            continue

        # Check time window
        dt = e.get("dt_obj")
        if dt:
            diff_hours = (dt - now_utc).total_seconds() / 3600.0
            e["hours_until"] = diff_hours
            if 0 <= diff_hours <= hours_ahead:
                e["in_window"] = True
            else:
                e["in_window"] = False
        else:
            e["hours_until"] = None
            e["in_window"] = False

        relevant.append(e)

    return relevant


def main():
    parser = argparse.ArgumentParser(
        prog="calendar.py",
        description="fx-news-calendar — Economic Calendar Monitor for Gold and Bitcoin"
    )
    parser.add_argument("--hours-ahead", type=float, default=4.0, help="Warning threshold in hours (default 4)")
    parser.add_argument("--symbol", choices=["XAUUSD", "BTCUSD", "ALL"], default="ALL", help="Symbol to inspect")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    parser.add_argument("--now", type=str, help='Pin UTC time e.g. "2026-11-02 13:45"')
    args = parser.parse_args()

    # Determine time
    if args.now:
        try:
            now_utc = _dt.datetime.strptime(args.now, "%Y-%m-%d %H:%M")
        except ValueError:
            now_utc = _dt.datetime.strptime(args.now, "%Y-%m-%d %H:%M:%S")
    else:
        now_utc = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)

    cache_file = Path(__file__).resolve().parents[2] / "trader" / "state" / "ff_calendar.xml"
    xml_data = fetch_calendar_xml(cache_file)

    if not xml_data:
        if args.json:
            print(json.dumps({"status": "error", "message": "Failed to fetch calendar XML"}, indent=2))
        else:
            print("⚠️  Could not reach ForexFactory economic calendar feed.")
        sys.exit(2)

    events = parse_events(xml_data, now_utc)
    symbols = ["XAUUSD", "BTCUSD"] if args.symbol == "ALL" else [args.symbol]

    results = {}
    has_imminent_high_impact = False

    for sym in symbols:
        rel = filter_for_symbol(events, sym, now_utc, args.hours_ahead)
        in_win = [e for e in rel if e.get("in_window")]
        if any(e.get("impact", "").lower() == "high" for e in in_win):
            has_imminent_high_impact = True
        results[sym] = {
            "imminent_events": in_win,
            "all_upcoming": [e for e in rel if e.get("hours_until") is not None and e.get("hours_until") > 0][:5],
        }

    if args.json:
        # Clean non-serializable dt_obj
        for sym, d in results.items():
            for e in d["imminent_events"]:
                e.pop("dt_obj", None)
            for e in d["all_upcoming"]:
                e.pop("dt_obj", None)
        print(json.dumps({
            "as_of_utc": now_utc.isoformat() + "Z",
            "hours_ahead": args.hours_ahead,
            "has_imminent_high_impact": has_imminent_high_impact,
            "data": results,
        }, indent=2))
        sys.exit(1 if has_imminent_high_impact else 0)

    # Human-readable output
    print(f"\n{'='*58}")
    print(f"  ECONOMIC CALENDAR — Next {args.hours_ahead:.0f}h window (UTC: {now_utc.strftime('%Y-%m-%d %H:%M')})")
    print(f"{'='*58}")

    for sym in symbols:
        print(f"\n  [{sym}]")
        imminent = results[sym]["imminent_events"]
        if not imminent:
            print(f"    ✅ Clear — no high-impact events scheduled in the next {args.hours_ahead:.0f} hours.")
        else:
            for e in imminent:
                h = e["hours_until"]
                time_str = f"in {h:.1f}h" if h is not None and h >= 0 else "now"
                impact_star = "★★★" if e["impact"].lower() == "high" else "★★☆"
                print(f"    ⚠️  {e['country']} {e['title']} [{impact_star}] {time_str}")
                if e["forecast"]:
                    print(f"        Forecast: {e['forecast']} | Prev: {e['previous']}")

        # Next upcoming
        upcoming = [e for e in results[sym]["all_upcoming"] if not e.get("in_window")][:3]
        if upcoming:
            print(f"    Upcoming:")
            for e in upcoming:
                h = e["hours_until"]
                time_str = f"in {h:.1f}h" if h is not None and h >= 0 else ""
                impact_star = "★★★" if e["impact"].lower() == "high" else "★★☆"
                print(f"      • {e['date']} {e['time']} ET — {e['country']} {e['title']} [{impact_star}] {time_str}")

    print(f"\n{'='*58}\n")
    sys.exit(1 if has_imminent_high_impact else 0)


if __name__ == "__main__":
    main()
