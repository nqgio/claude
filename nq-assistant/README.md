# NQ Assistant

A Windows app that watches NQ or MNQ on the 1-minute chart from 9:30 to 11:00 AM Eastern, detects
one specific setup as prices trade, and alerts you. **It only alerts. It has no code that can place,
change or cancel an order, and it never connects to a brokerage account.** You make every trade
yourself.

It starts in simulation mode with invented prices, so you can try everything without a data
subscription. An alert is not advice and does not predict the outcome.

## Install

You need Windows 10 or 11 and Python 3.12 or 3.13 (`winget install Python.Python.3.12`).

1. Download this folder and double-click `Install.bat`. No administrator rights are needed.
2. The dashboard opens. Later, use the **NQ Assistant** shortcut on your desktop.

Everything goes in `%USERPROFILE%\NQAssistant` (for example `C:\Users\you\NQAssistant`): `app` is the code, `venv` its Python packages, and
`data` your settings, journal, recordings and logs. To update, run `Install.bat` from the new
version; your data stays. To remove it, run `windows\Uninstall.bat`.

## First steps

1. Watch a simulated session. On **Settings**, under Market data, choose a scenario, then use
   **Start a new session** on the Live page. **Cut the data** shows how alerts are held back when
   prices stop.
2. On **Settings**, try each alert sound and set your risk limits.
3. Read [how the rules were interpreted](docs/STRATEGY_RULES.md), above all the part on
   reward-to-risk. It decides how many entry alerts you get.
4. Connect live prices.

## Connect live prices

[docs/DATA_PROVIDERS.md](docs/DATA_PROVIDERS.md) compares the options and costs.

**Databento.** Subscribe to the CME plan, create an API key, then on **Settings** save the key and
choose *Databento (live)*.

**NinjaTrader.** NinjaTrader 8 has to be running with a live data connection.
1. Copy `windows\NqaBridge.cs` to `Documents\NinjaTrader 8\bin\Custom\Indicators`.
2. In NinjaTrader open New > NinjaScript Editor and press F5 to compile.
3. Open a **1-minute** chart of the front-month contract with the *CME US Index Futures ETH* trading
   hours and at least 5 days loaded, and add the *NqaBridge* indicator. Save the workspace.
4. On **Settings** choose *NinjaTrader on this PC (live)*.

Have the chart open before 9:30. After a late start the app only looks at setups that form from then
on.

Keys are kept in Windows Credential Manager, never in a file.

## Every trading day

A scheduled task starts the app at 8:55 AM Eastern on weekdays and wakes the PC from sleep. At 9:00
it connects and marks levels, from 9:30 to 11:00 it can alert, and then it writes the session
summary. It works out weekends, CME holidays and daylight saving itself. You must be signed in to
Windows (a locked screen is fine). Windows cannot start it from a PC that is turned off, and some
power plans block wake timers.

If the app crashes or freezes, a second process restarts it, tells you, and it catches up on what it
missed. Alerts for things that happened while it was down are not sent.

Stopping it (the *Stop NQ Assistant* shortcut in that folder) keeps it off until you start it or the next trading day.

## Backtest

    cd %USERPROFILE%\NQAssistant\app
    ..\venv\Scripts\python -m nqa import-data databento
    ..\venv\Scripts\python -m nqa backtest

The download quotes its cost and asks before it starts. Without Databento,
`import-data tradingview-csv FILE` takes a 1-minute chart export; those sessions cannot show what
happened first inside a minute, so affected trades are marked ambiguous instead of guessed. Live
sessions are recorded and can be added with `import-data recorded`. Results appear on the
**Backtests** page.

`backtest --synthetic 20` uses invented prices. It tests the software, not the strategy.

## If something is wrong

- **Signals suspended**: prices are missing, late or disconnected. The app reconnects by itself.
- **No Windows notification**: check Settings > System > Notifications in Windows, and Do Not
  Disturb. Then use *Try an alert* on the Settings page.
- **It does not open**: read `app.log` and `supervisor.log` in `%USERPROFILE%\NQAssistant\data\logs`.

## For development

    pip install -r requirements-dev.txt
    python -m pytest -n 4
    cd frontend && npm ci && npm run build     # writes nqa/web

[PROGRESS.md](PROGRESS.md) says what is done, tested and still open.
