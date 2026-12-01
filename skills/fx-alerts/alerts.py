"""
fx-alerts / alerts.py
=====================
Watches price levels for XAUUSD and BTCUSD using MT5 live ticks,
with fallback to Yahoo Finance chart API.

Subcommands
-----------
  add    --from-plan              Add stop/target/flat-by from trader/plan.json
         --symbol SYM --stop P   Add a stop alert (fire when price <= P)
         --symbol SYM --target P Add a target alert (fire when price >= P)
         --at HH:MM --label TEXT Add a UTC time alert
         --symbol SYM --pct N    Add a percent-move alert
         --session-open london|ny|asia  Add a session-open time alert
  check                          Check all active alerts; ring triggered ones
  quote  SYMBOL [--write]        Print current price; optionally write prices.json
  list                           List all alerts
  reset  RULE_ID                 Re-arm an alert (allow it to ring again today)
  clock                          Show UTC time, market open status, next session
"""

import argparse
import json
import os
import sys
import urllib.request
import urllib.error
from datetime import date, datetime, time, timezone, timedelta

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── paths ─────────────────────────────────────────────────────────────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_HERE, "..", ".."))
TRADER_DIR    = os.path.join(_ROOT, "trader")
STATE_DIR     = os.path.join(TRADER_DIR, "state")
ALERTS_FILE   = os.path.join(TRADER_DIR, "alerts.json")
PLAN_FILE     = os.path.join(TRADER_DIR, "plan.json")
PRICES_FILE   = os.path.join(TRADER_DIR, "prices.json")
ALERTS_STATE  = os.path.join(STATE_DIR, "alerts.json")


def _ensure_dirs():
    os.makedirs(STATE_DIR, exist_ok=True)
    os.makedirs(TRADER_DIR, exist_ok=True)


def _today() -> str:
    return date.today().isoformat()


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


# ── Yahoo Finance ticker mapping ──────────────────────────────────────────────
_YAHOO_MAP = {
    "XAUUSD": "GC=F",
    "GOLD":   "GC=F",
    "BTCUSD": "BTC-USD",
    "BTC":    "BTC-USD",
}

def _yahoo_ticker(symbol: str) -> str:
    return _YAHOO_MAP.get(symbol.upper(), symbol)


# ── price fetching ─────────────────────────────────────────────────────────────
def _price_mt5(symbol: str):
    """Return (bid, spread_pips) or None if MT5 unavailable."""
    try:
        import MetaTrader5 as mt5
        if not mt5.initialize(timeout=3000):
            return None
        tick = mt5.symbol_info_tick(symbol)
        info = mt5.symbol_info(symbol)
        if tick is None:
            mt5.shutdown()
            return None
        bid = tick.bid
        spread = None
        if info and info.point and info.point > 0:
            spread_pts = tick.ask - tick.bid
            spread = round(spread_pts / info.point)
        mt5.shutdown()
        return bid, spread
    except Exception:
        return None


def _price_yahoo(symbol: str):
    """Return (price, prev_close) or None."""
    yticker = _yahoo_ticker(symbol)
    url = (
        f"https://query2.finance.yahoo.com/v8/finance/chart/{yticker}"
        f"?interval=1d&range=2d"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
        result = data["chart"]["result"][0]
        meta = result["meta"]
        price = meta.get("regularMarketPrice") or meta.get("previousClose")
        prev  = meta.get("chartPreviousClose") or meta.get("previousClose")
        return price, prev
    except Exception:
        return None


def _get_price(symbol: str):
    """Try MT5 first, then Yahoo. Returns (price, spread_pips_or_None, prev_close_or_None)."""
    mt5_result = _price_mt5(symbol)
    if mt5_result is not None:
        bid, spread = mt5_result
        return bid, spread, None

    yresult = _price_yahoo(symbol)
    if yresult is not None:
        price, prev = yresult
        return price, None, prev

    return None, None, None


# ── market hours ──────────────────────────────────────────────────────────────
# Forex: closed from Saturday 22:00 UTC to Sunday 22:00 UTC
# BTC:   always open

_SESSIONS = {
    "asia":   time(0, 0),    # 00:00 UTC (Tokyo open)
    "london": time(8, 0),    # 08:00 UTC
    "ny":     time(13, 0),   # 13:00 UTC
}

def _forex_open(dt: datetime = None) -> bool:
    if dt is None:
        dt = _now_utc()
    wd = dt.weekday()  # 0=Mon … 6=Sun
    t  = dt.time().replace(tzinfo=None)
    # Saturday after 22:00 UTC → closed
    if wd == 5 and t >= time(22, 0):
        return False
    # All Sunday until 22:00 UTC → closed
    if wd == 6 and t < time(22, 0):
        return False
    return True


def _next_session(dt: datetime = None):
    """Return (session_name, datetime_utc) of the next session open."""
    if dt is None:
        dt = _now_utc()
    cur_time = dt.time().replace(tzinfo=None)
    cur_date = dt.date()
    # Find next session today or tomorrow
    for offset_days in range(2):
        check_date = cur_date + timedelta(days=offset_days)
        for name, t in sorted(_SESSIONS.items(), key=lambda x: x[1]):
            candidate = datetime.combine(check_date, t, tzinfo=timezone.utc)
            if candidate > dt:
                return name, candidate
    return None, None


# ── alerts CRUD ───────────────────────────────────────────────────────────────
def _load_alerts():
    return _load_json(ALERTS_FILE, [])


def _save_alerts(alerts):
    _save_json(ALERTS_FILE, alerts)


def _load_alert_state():
    return _load_json(ALERTS_STATE, {"rang": []})


def _save_alert_state(state):
    _save_json(ALERTS_STATE, state)


def _already_rang(alert_id: str, state: dict) -> bool:
    today = _today()
    for r in state.get("rang", []):
        if r.get("id") == alert_id and r.get("date") == today:
            return True
    return False


def _mark_rang(alert_id: str, state: dict, symbol: str = None, price: float = None):
    state.setdefault("rang", []).append({
        "id":     alert_id,
        "date":   _today(),
        "rang_at": _now_utc().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "symbol": symbol,
        "price":  price,
    })


# ── ADD ───────────────────────────────────────────────────────────────────────
def cmd_add(args):
    alerts = _load_alerts()
    today  = _today()

    if args.from_plan:
        plan = _load_json(PLAN_FILE, {})
        if not plan:
            print("ERROR: trader/plan.json not found or empty. Run fx-exit first.")
            sys.exit(1)
        sym    = plan.get("symbol", "XAUUSD").upper()
        sl     = plan.get("sl")
        tp     = plan.get("tp")
        flat_t = plan.get("flat_by")  # e.g. "16:45"

        added = []
        if sl:
            aid = f"{sym.lower()}-plan-stop"
            alerts = [a for a in alerts if a.get("id") != aid]
            alerts.append({"id": aid, "type": "stop", "symbol": sym,
                            "price": sl, "date": today, "label": f"{sym} stop"})
            added.append(f"stop @ {sl}")
        if tp:
            aid = f"{sym.lower()}-plan-target"
            alerts = [a for a in alerts if a.get("id") != aid]
            alerts.append({"id": aid, "type": "target", "symbol": sym,
                            "price": tp, "date": today, "label": f"{sym} target"})
            added.append(f"target @ {tp}")
        if flat_t:
            aid = "flat-by"
            alerts = [a for a in alerts if a.get("id") != aid]
            alerts.append({"id": aid, "type": "time", "at": flat_t,
                            "date": today, "label": "flat by close"})
            added.append(f"flat-by @ {flat_t} UTC")
        _save_alerts(alerts)
        print(f"Added {len(added)} alerts from plan: {', '.join(added)}")
        return

    if args.symbol and args.stop is not None:
        sym = args.symbol.upper()
        aid = f"{sym.lower()}-stop-{args.stop}"
        alerts.append({"id": aid, "type": "stop", "symbol": sym,
                        "price": args.stop, "date": today, "label": f"{sym} stop {args.stop}"})
        _save_alerts(alerts)
        print(f"Added stop alert: {sym} <= {args.stop}  id={aid}")
        return

    if args.symbol and args.target is not None:
        sym = args.symbol.upper()
        aid = f"{sym.lower()}-target-{args.target}"
        alerts.append({"id": aid, "type": "target", "symbol": sym,
                        "price": args.target, "date": today, "label": f"{sym} target {args.target}"})
        _save_alerts(alerts)
        print(f"Added target alert: {sym} >= {args.target}  id={aid}")
        return

    if args.at and args.label:
        aid = f"time-{args.at.replace(':','')}-{args.label.lower().replace(' ','-')}"
        alerts.append({"id": aid, "type": "time", "at": args.at,
                        "date": today, "label": args.label})
        _save_alerts(alerts)
        print(f"Added time alert: {args.at} UTC — {args.label}  id={aid}")
        return

    if args.symbol and args.pct is not None:
        sym = args.symbol.upper()
        aid = f"{sym.lower()}-pct-{args.pct}"
        alerts.append({"id": aid, "type": "pct_move", "symbol": sym,
                        "pct": args.pct, "date": today,
                        "label": f"{sym} {args.pct:+.1f}% from prev close"})
        _save_alerts(alerts)
        print(f"Added percent-move alert: {sym} moves {args.pct:+.1f}%  id={aid}")
        return

    if args.session_open:
        name = args.session_open.lower()
        t    = _SESSIONS.get(name)
        if t is None:
            print(f"ERROR: unknown session '{name}'. Choose: london, ny, asia")
            sys.exit(1)
        aid = f"session-open-{name}"
        alerts = [a for a in alerts if a.get("id") != aid]
        hhmm = t.strftime("%H:%M")
        alerts.append({"id": aid, "type": "session_open", "at": hhmm,
                        "date": today, "label": f"{name.title()} session open"})
        _save_alerts(alerts)
        print(f"Added session-open alert: {name} @ {hhmm} UTC  id={aid}")
        return

    print("ERROR: no recognisable add flags. Try --from-plan, --stop, --target, --at, --pct, or --session-open")
    sys.exit(1)


# ── CHECK ─────────────────────────────────────────────────────────────────────
def cmd_check():
    alerts = _load_alerts()
    state  = _load_alert_state()
    now    = _now_utc()
    today  = _today()

    if not alerts:
        print("No alerts configured. Run: alerts.py add --from-plan")
        sys.exit(1)

    rang_any = False
    # Cache prices to avoid multiple fetches
    price_cache = {}

    for alert in alerts:
        alert_id = alert.get("id", "?")
        a_date   = alert.get("date", today)

        # Skip old alerts (not today's)
        if a_date < today:
            continue

        if _already_rang(alert_id, state):
            continue

        atype = alert.get("type")

        if atype in ("stop", "target", "pct_move"):
            sym = alert.get("symbol", "")
            if sym not in price_cache:
                p, spread, prev = _get_price(sym)
                price_cache[sym] = (p, spread, prev)
            price, spread, prev = price_cache[sym]

            if price is None:
                print(f"  [{alert_id}] ⚠ could not fetch price for {sym}")
                continue

            triggered = False
            label = alert.get("label", alert_id)

            if atype == "stop":
                level = alert.get("price")
                if price <= level:
                    triggered = True
                    msg = f"🔔 STOP HIT  {sym} @ {price:.2f}  (stop {level:.2f})"
            elif atype == "target":
                level = alert.get("price")
                if price >= level:
                    triggered = True
                    msg = f"🔔 TARGET HIT  {sym} @ {price:.2f}  (target {level:.2f})"
            elif atype == "pct_move":
                pct_thresh = alert.get("pct", 1.0)
                if prev and prev > 0:
                    pct_move = (price - prev) / prev * 100
                    if abs(pct_move) >= abs(pct_thresh):
                        triggered = True
                        direction = "+" if pct_move >= 0 else ""
                        msg = f"🔔 PCT MOVE  {sym} {direction}{pct_move:.2f}% from prev close {prev:.2f}"
                else:
                    print(f"  [{alert_id}] ⚠ no prev-close available for pct_move check")
                    continue

            if triggered:
                print(msg)
                _mark_rang(alert_id, state, sym, price)
                rang_any = True
            else:
                price_str = f"{price:.4f}" if price < 10 else f"{price:.2f}"
                if atype == "stop":
                    print(f"  [{alert_id}] {sym} {price_str} vs stop {alert.get('price')} — not triggered")
                elif atype == "target":
                    print(f"  [{alert_id}] {sym} {price_str} vs target {alert.get('price')} — not triggered")

        elif atype in ("time", "session_open"):
            at_str = alert.get("at", "")
            try:
                hh, mm = map(int, at_str.split(":"))
                alert_time = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            except Exception:
                print(f"  [{alert_id}] ⚠ bad time format: {at_str}")
                continue
            if now >= alert_time:
                label = alert.get("label", alert_id)
                print(f"🔔 TIME ALERT  {label}  ({at_str} UTC)")
                _mark_rang(alert_id, state, None, None)
                rang_any = True
            else:
                diff = alert_time - now
                mins = int(diff.total_seconds() // 60)
                print(f"  [{alert_id}] {alert.get('label','')} in {mins}m")

    _save_alert_state(state)
    if not rang_any:
        print("No alerts triggered.")
        sys.exit(1)
    sys.exit(0)


# ── QUOTE ─────────────────────────────────────────────────────────────────────
def cmd_quote(symbol: str, write: bool):
    sym = symbol.upper()
    price, spread, prev = _get_price(sym)

    if price is None:
        print(f"ERROR: could not fetch price for {sym}")
        sys.exit(1)

    p_str = f"{price:.4f}" if price < 10 else f"{price:.2f}"
    print(f"{sym}  {p_str}", end="")
    if spread is not None:
        print(f"  spread {spread} pts", end="")
    if prev and prev > 0:
        chg = (price - prev) / prev * 100
        print(f"  {chg:+.2f}% vs prev close {prev:.2f}", end="")
    print()

    if write:
        prices = _load_json(PRICES_FILE, {"prices": {}, "spread_pips": {}})
        prices["as_of"] = _now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")
        prices.setdefault("prices", {})[sym] = price
        if spread is not None:
            prices.setdefault("spread_pips", {})[sym] = spread
        _save_json(PRICES_FILE, prices)
        print(f"Written to trader/prices.json")


# ── LIST ──────────────────────────────────────────────────────────────────────
def cmd_list():
    alerts = _load_alerts()
    state  = _load_alert_state()
    today  = _today()
    if not alerts:
        print("No alerts. Run: alerts.py add --from-plan")
        return
    print(f"Alerts ({len(alerts)} total):")
    for a in alerts:
        aid   = a.get("id", "?")
        rang  = _already_rang(aid, state)
        atype = a.get("type", "?")
        sym   = a.get("symbol", "")
        price = a.get("price", "")
        at    = a.get("at", "")
        label = a.get("label", "")
        status = "✓ RANG" if rang else "○ armed"
        if atype in ("stop", "target"):
            print(f"  {status}  [{aid}]  {atype}  {sym} @ {price}  — {label}")
        elif atype in ("time", "session_open"):
            print(f"  {status}  [{aid}]  {atype}  {at} UTC  — {label}")
        elif atype == "pct_move":
            print(f"  {status}  [{aid}]  pct_move  {sym} {a.get('pct',0):+.1f}%  — {label}")
        else:
            print(f"  {status}  [{aid}]  {atype}  {label}")


# ── RESET ─────────────────────────────────────────────────────────────────────
def cmd_reset(rule_id: str):
    state = _load_alert_state()
    today = _today()
    before = len(state.get("rang", []))
    state["rang"] = [r for r in state.get("rang", [])
                     if not (r.get("id") == rule_id and r.get("date") == today)]
    after = len(state["rang"])
    _save_alert_state(state)
    if before > after:
        print(f"Alert '{rule_id}' reset — will ring again today.")
    else:
        print(f"Alert '{rule_id}' was not marked as rang today.")


# ── CLOCK ─────────────────────────────────────────────────────────────────────
def cmd_clock():
    now = _now_utc()
    print(f"UTC now : {now.strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print(f"Weekday : {now.strftime('%A')}")

    is_open = _forex_open(now)
    if is_open:
        print("Forex   : OPEN  (Mon 00:00 – Fri 22:00 UTC)")
    else:
        print("Forex   : CLOSED  (Sat 22:00 – Sun 22:00 UTC)")
    print("BTC     : ALWAYS OPEN (24/7)")

    name, next_dt = _next_session(now)
    if name and next_dt:
        diff = next_dt - now
        h    = int(diff.total_seconds() // 3600)
        m    = int((diff.total_seconds() % 3600) // 60)
        print(f"Next session: {name.title()} opens {next_dt.strftime('%Y-%m-%d %H:%M')} UTC (in {h}h {m}m)")

    print()
    print("Session open times (UTC):")
    for sname, t in sorted(_SESSIONS.items(), key=lambda x: x[1]):
        print(f"  {sname.title():<8} {t.strftime('%H:%M')}")


# ── CLI ───────────────────────────────────────────────────────────────────────
def main():
    _ensure_dirs()
    parser = argparse.ArgumentParser(
        description="fx-alerts: price & time alerts for XAUUSD / BTCUSD via MT5",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # add
    p_add = sub.add_parser("add", help="Add an alert")
    p_add.add_argument("--from-plan", action="store_true")
    p_add.add_argument("--symbol")
    p_add.add_argument("--stop",   type=float)
    p_add.add_argument("--target", type=float)
    p_add.add_argument("--at",     help="HH:MM UTC time")
    p_add.add_argument("--label")
    p_add.add_argument("--pct",    type=float)
    p_add.add_argument("--session-open", choices=["london", "ny", "asia"])

    # check
    sub.add_parser("check", help="Check all alerts and ring triggered ones")

    # quote
    p_q = sub.add_parser("quote", help="Get current price for a symbol")
    p_q.add_argument("symbol")
    p_q.add_argument("--write", action="store_true", help="Write to trader/prices.json")

    # list
    sub.add_parser("list", help="List all alerts")

    # reset
    p_rst = sub.add_parser("reset", help="Re-arm an alert")
    p_rst.add_argument("rule_id")

    # clock
    sub.add_parser("clock", help="Show UTC time and market hours")

    args = parser.parse_args()

    if args.cmd == "add":
        cmd_add(args)
    elif args.cmd == "check":
        cmd_check()
    elif args.cmd == "quote":
        cmd_quote(args.symbol, args.write)
    elif args.cmd == "list":
        cmd_list()
    elif args.cmd == "reset":
        cmd_reset(args.rule_id)
    elif args.cmd == "clock":
        cmd_clock()


if __name__ == "__main__":
    main()
