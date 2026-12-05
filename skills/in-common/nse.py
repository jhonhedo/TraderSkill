"""
in-common/nse.py
----------------
Shared helpers for the Indian-market (in-*) skills: paths, config, IST time,
NSE session rules, Yahoo Finance bars, and the opening-range-breakout logic.

Paper trading only. Yahoo index data is free but may lag the exchange by a
little; never treat it as an execution feed.
"""

from __future__ import annotations

import json
import math
import os
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[2]
# SM_INDIA_DIR points the skills at another state folder (e.g. a test sandbox).
INDIA = Path(os.environ.get("SM_INDIA_DIR") or ROOT / "trader" / "india")
STATE = INDIA / "state"
CONFIG_FILE = INDIA / "config.json"
WATCHLIST_FILE = INDIA / "watchlist.json"
ENTRY_FILE = INDIA / "entry.json"
PLAN_FILE = INDIA / "plan.json"
ORDERS_FILE = INDIA / "orders.json"
PORTFOLIO_FILE = INDIA / "portfolio.json"
RISK_FILE = STATE / "risk.json"
BROKER_FILE = STATE / "broker.json"

# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------
IST = timezone(timedelta(hours=5, minutes=30))
MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)
BAR_SECONDS = 300

DEFAULT_CONFIG = {
    "paper": True,
    "broker": "paper",
    "data_source": "upstox",
    "symbols": {
        "NIFTY": {"upstox": "NSE_INDEX|Nifty 50", "yahoo": "^NSEI", "lot_size": 65, "tick": 0.05},
        "BANKNIFTY": {"upstox": "NSE_INDEX|Nifty Bank", "yahoo": "^NSEBANK", "lot_size": 30, "tick": 0.05},
    },
    "capital_inr": 500000,
    "margin_pct": 12,
    "cash_buffer_pct": 10,
    "max_loss_per_trade_inr": 5000,
    "max_daily_loss_inr": 15000,
    "max_trades_per_day": 3,
    "max_lots": 2,
    "min_reward_risk": 1.5,
    "min_risk_points": 10,
    "require_stop": True,
    "allow_short": True,
    "or_minutes": 15,
    "no_entries_before": "09:30",
    "no_entries_after": "14:30",
    "flat_by": "15:15",
    "slippage_points": 1.0,
    "holidays": [],
    "blocked": [],
}


def now_ist(override: str | None = None) -> datetime:
    """Current IST time, or a pinned 'YYYY-MM-DD HH:MM' (IST) for replays."""
    if override:
        return datetime.strptime(override, "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    return datetime.now(IST)


def parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def at(day: date, t: time) -> datetime:
    return datetime.combine(day, t, tzinfo=IST)


def market_status(now: datetime, cfg: dict) -> tuple[bool, str]:
    """(is_open, reason) for the NSE cash/F&O session."""
    if now.weekday() >= 5:
        return False, "weekend"
    if now.date().isoformat() in set(cfg.get("holidays", [])):
        return False, "NSE holiday"
    t = now.time()
    if t < MARKET_OPEN:
        return False, "pre-open (opens 09:15 IST)"
    if t >= MARKET_CLOSE:
        return False, "closed (15:30 IST)"
    return True, "open"


# ---------------------------------------------------------------------------
# JSON / config
# ---------------------------------------------------------------------------

def load_json(path: Path, default=None):
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    user = load_json(CONFIG_FILE, {}) or {}
    cfg.update(user)
    return cfg


def symbol_info(cfg: dict, symbol: str) -> dict:
    sym = symbol.upper()
    info = cfg["symbols"].get(sym)
    if not info:
        known = ", ".join(cfg["symbols"])
        raise SystemExit(f"Unknown symbol {symbol}. Configured: {known}")
    return info


def round_tick(x: float, tick: float, mode: str = "nearest") -> float:
    n = x / tick
    n = math.floor(n + 1e-9) if mode == "down" else math.ceil(n - 1e-9) if mode == "up" else round(n)
    return round(n * tick, 2)


def inr(x: float) -> str:
    sign = "-" if x < 0 else ""
    return f"{sign}₹{abs(x):,.0f}"


# ---------------------------------------------------------------------------
# Yahoo Finance bars
# ---------------------------------------------------------------------------

def fetch_bars(yahoo_symbol: str, interval: str = "5m", range_: str = "5d") -> list[dict]:
    """OHLC bars oldest-first: {t, dt (IST), o, h, l, c, v}. Raises on failure."""
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + urllib.parse.quote(yahoo_symbol)
        + f"?interval={interval}&range={range_}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    result = (data.get("chart") or {}).get("result")
    if not result:
        raise RuntimeError(f"No data from Yahoo for {yahoo_symbol}")
    res = result[0]
    q = res["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(res.get("timestamp") or []):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        bars.append({
            "t": t,
            "dt": datetime.fromtimestamp(t, IST),
            "o": float(o), "h": float(h), "l": float(l), "c": float(c),
            "v": (q.get("volume") or [0] * (i + 1))[i] or 0,
        })
    return bars


def session_bars(bars: list[dict], day: date, now: datetime) -> list[dict]:
    """Completed 5-minute bars inside 09:15-15:30 IST on `day`."""
    start, end = at(day, MARKET_OPEN), at(day, MARKET_CLOSE)
    now_ts = now.timestamp()
    return [
        b for b in bars
        if start <= b["dt"] < end and b["t"] + BAR_SECONDS <= now_ts
    ]


def last_price(yahoo_symbol: str, now: datetime | None = None) -> tuple[float, datetime]:
    bars = fetch_bars(yahoo_symbol, "1m", "1d")
    if now is not None:
        bars = [b for b in bars if b["dt"] <= now] or bars
    if not bars:
        raise RuntimeError(f"No recent price for {yahoo_symbol}")
    b = bars[-1]
    return b["c"], b["dt"]


# ---------------------------------------------------------------------------
# Source-aware data: Upstox first (exchange data, no login), Yahoo as fallback
# ---------------------------------------------------------------------------

def _sources(cfg: dict) -> list[str]:
    first = cfg.get("data_source", "upstox")
    return [first] + [s for s in ("upstox", "yahoo") if s != first]


def intraday_bars(cfg: dict, symbol: str, minutes: int = 5) -> list[dict]:
    """Bars for the last few sessions including today, from the first source that answers."""
    import upstox  # same folder
    info = symbol_info(cfg, symbol)
    errors = []
    for src in _sources(cfg):
        try:
            if src == "upstox" and info.get("upstox"):
                bars = upstox.recent(info["upstox"], minutes, days=7)
            elif src == "yahoo" and info.get("yahoo"):
                bars = fetch_bars(info["yahoo"], f"{minutes}m", "5d")
            else:
                continue
            if bars:
                return bars
            errors.append(f"{src}: no bars")
        except Exception as e:
            errors.append(f"{src}: {e}")
    raise RuntimeError(f"No data for {symbol} ({'; '.join(errors)})")


def latest_price(cfg: dict, symbol: str, now: datetime | None = None) -> tuple[float, datetime]:
    """Close of the newest 1-minute bar at or before `now`."""
    import upstox
    info = symbol_info(cfg, symbol)
    errors = []
    for src in _sources(cfg):
        try:
            if src == "upstox" and info.get("upstox"):
                bars = upstox.intraday(info["upstox"], 1)
            elif src == "yahoo" and info.get("yahoo"):
                bars = fetch_bars(info["yahoo"], "1m", "1d")
            else:
                continue
            if now is not None:
                bars = [b for b in bars if b["dt"] <= now]
            if bars:
                return bars[-1]["c"], bars[-1]["dt"]
            errors.append(f"{src}: no bars")
        except Exception as e:
            errors.append(f"{src}: {e}")
    raise RuntimeError(f"No recent price for {symbol} ({'; '.join(errors)})")


# ---------------------------------------------------------------------------
# Opening-range breakout
# ---------------------------------------------------------------------------

def orb_state(symbol: str, bars: list[dict], cfg: dict, now: datetime,
              day: date | None = None) -> dict:
    """
    Evaluate the 09:15 IST opening-range breakout for one day.

    Status: NO_SESSION | NOT_OPEN_YET | RANGE_FORMING | WAITING | TRIGGERED | EXPIRED
    A trigger is the first completed 5-minute bar that CLOSES above the range
    high (long) or below the range low (short, if allow_short), at or after
    no_entries_before and before no_entries_after.
    """
    day = day or now.date()
    or_min = int(cfg["or_minutes"])
    open_dt = at(day, MARKET_OPEN)
    range_end = open_dt + timedelta(minutes=or_min)
    first_entry = max(range_end, at(day, parse_hhmm(cfg["no_entries_before"])))
    last_entry = at(day, parse_hhmm(cfg["no_entries_after"]))
    tick = symbol_info(cfg, symbol)["tick"]

    out = {
        "symbol": symbol, "date": day.isoformat(), "setup": "orb",
        "or_minutes": or_min, "status": None, "side": None,
        "or_high": None, "or_low": None, "trigger_time": None,
        "trigger_price": None, "last_close": None, "points_to_high": None,
        "points_to_low": None,
    }
    sb = session_bars(bars, day, now)
    if now < open_dt:
        out["status"] = "NOT_OPEN_YET"
        return out
    # allow ~10 minutes for the first bars to show up in the Yahoo feed
    grace = range_end + timedelta(minutes=10)
    if not sb:
        out["status"] = "RANGE_FORMING" if now < grace else "NO_SESSION"
        return out

    out["last_close"] = sb[-1]["c"]
    rng = [b for b in sb if b["dt"] < range_end]
    expected = or_min // 5
    if len(rng) < expected:
        out["status"] = "RANGE_FORMING" if now < grace else "NO_SESSION"
        return out

    hi = round_tick(max(b["h"] for b in rng), tick)
    lo = round_tick(min(b["l"] for b in rng), tick)
    out.update(or_high=hi, or_low=lo)

    for b in sb:
        close_dt = b["dt"] + timedelta(seconds=BAR_SECONDS)
        if b["dt"] < range_end or close_dt < first_entry or close_dt > last_entry:
            continue
        side = ("buy" if (b["c"] > hi and cfg.get("allow_long", True))
                else "sell" if (b["c"] < lo and cfg["allow_short"]) else None)
        if side:
            out.update(status="TRIGGERED", side=side,
                       trigger_time=close_dt.isoformat(),
                       trigger_price=round(b["c"], 2))
            return out

    last = sb[-1]["c"]
    out["points_to_high"] = round(hi - last, 2)
    out["points_to_low"] = round(last - lo, 2)
    out["status"] = "EXPIRED" if now >= last_entry else "WAITING"
    return out


def print_orb(r: dict) -> None:
    s = r["status"]
    head = f"{r['symbol']}  {r['date']}  ORB {r['or_minutes']}m"
    print(head)
    if r["or_high"] is not None:
        print(f"  Range: {r['or_low']:,.2f} - {r['or_high']:,.2f}  "
              f"({r['or_high'] - r['or_low']:,.2f} pts)")
    if s == "TRIGGERED":
        t = datetime.fromisoformat(r["trigger_time"]).strftime("%H:%M")
        print(f"  TRIGGERED {r['side'].upper()} at {t} IST, close {r['trigger_price']:,.2f}")
    elif s == "WAITING":
        print(f"  WAITING  last {r['last_close']:,.2f} | "
              f"{r['points_to_high']:,.2f} pts below high, {r['points_to_low']:,.2f} pts above low")
    elif s == "EXPIRED":
        print(f"  EXPIRED  no breakout before the entry cut-off (last {r['last_close']:,.2f})")
    else:
        print(f"  {s}")
