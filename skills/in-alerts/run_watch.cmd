@echo off
rem Runs the NIFTY / BANKNIFTY ORB watch with Telegram alerts.
rem Started by the "SM India ORB alerts" scheduled task each weekday morning.
cd /d "%~dp0..\.."
if not exist trader\india\state mkdir trader\india\state
echo ===== %date% %time% >> trader\india\state\watch.log
py -u "skills\in-entry\entry.py" watch --notify --write >> trader\india\state\watch.log 2>&1
