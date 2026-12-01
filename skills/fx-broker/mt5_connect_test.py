#!/usr/bin/env python3
"""
MT5 Connection Test — run this first to verify your demo account is connected.

Usage:
    py -3.12 mt5_connect_test.py
    py -3.12 mt5_connect_test.py --login 12345678 --server "ICMarkets-Demo"
"""

import sys
import argparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    import MetaTrader5 as mt5
except ImportError:
    print("ERROR: MetaTrader5 package not installed.")
    print("Fix:   py -3.12 -m pip install MetaTrader5")
    sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description="Test MT5 demo account connection")
    parser.add_argument("--login",    type=int,   help="MT5 account login number (optional)")
    parser.add_argument("--password", type=str,   help="MT5 account password (optional)")
    parser.add_argument("--server",   type=str,   help='MT5 server name, e.g. "ICMarkets-Demo"')
    args = parser.parse_args()

    print("=" * 55)
    print("  MT5 Connection Test — FX Trader Skills")
    print("=" * 55)

    # --- Initialize ---
    kwargs = {}
    if args.login:    kwargs["login"]    = args.login
    if args.password: kwargs["password"] = args.password
    if args.server:   kwargs["server"]   = args.server

    if not mt5.initialize(**kwargs):
        err = mt5.last_error()
        print(f"\n❌ FAILED to connect to MT5 terminal.")
        print(f"   Error: {err}")
        print()
        print("Checklist:")
        print("  1. MetaTrader 5 is installed and OPEN")
        print("  2. You are logged into a DEMO account")
        print("  3. Tools > Options > Expert Advisors:")
        print("     ☑ Allow automated trading")
        print("     ☑ Allow DLL imports")
        print()
        print("If MT5 is not installed, download free from:")
        print("  https://www.metatrader5.com/en/download")
        sys.exit(1)

    # --- Account Info ---
    info = mt5.account_info()
    if info is None:
        print("❌ Connected to MT5 but could not read account info.")
        mt5.shutdown()
        sys.exit(1)

    print(f"\n✅ Connected to MetaTrader 5!")
    print()
    print(f"  Account   : {info.login}")
    print(f"  Name      : {info.name}")
    print(f"  Server    : {info.server}")
    print(f"  Broker    : {info.company}")
    print(f"  Currency  : {info.currency}")
    print(f"  Balance   : {info.balance:,.2f} {info.currency}")
    print(f"  Equity    : {info.equity:,.2f} {info.currency}")
    print(f"  Margin    : {info.margin:,.2f} {info.currency}")
    print(f"  Free Margin: {info.margin_free:,.2f} {info.currency}")
    print(f"  Leverage  : 1:{info.leverage}")
    demo_flag = "✅ DEMO" if info.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO else "⚠️  LIVE — be careful!"
    print(f"  Mode      : {demo_flag}")

    # --- Check symbols ---
    print()
    print("  Checking symbols:")
    for sym in ["XAUUSD", "BTCUSD", "BTCUSD.", "XAUUSD."]:
        s = mt5.symbol_info(sym)
        if s and s.visible:
            tick = mt5.symbol_info_tick(sym)
            bid  = tick.bid if tick else "N/A"
            spread = s.spread
            print(f"    ✅ {sym:10s}  bid={bid}  spread={spread} pts  "
                  f"lot_min={s.volume_min}  lot_step={s.volume_step}")
        else:
            print(f"    ❌ {sym:10s}  not found or not visible in Market Watch")

    print()
    print("  Tip: If XAUUSD or BTCUSD is ❌, right-click Market Watch in MT5")
    print("       → Show All  (or search for the symbol and add it)")

    # --- MT5 version ---
    ver = mt5.version()
    if ver:
        print(f"\n  MT5 Build  : {ver[1]}  (terminal version)")

    mt5.shutdown()
    print()
    print("✅ All done. MT5 is ready for fx-trader skills.")
    print()
    print("Next steps:")
    print("  1. Run: py -3.12 skills/fx-scanner/scan.py daily")
    print("  2. Run: py -3.12 skills/fx-scanner/scan.py orb --session ny")
    print("  3. Full workflow: fx-scanner → fx-news → fx-entry → fx-exit")
    print("                    → fx-timemachine → fx-budget → fx-risk → fx-broker")


if __name__ == "__main__":
    main()

