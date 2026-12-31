# Progress

Read this first when resuming. Last updated December 31, 2026. Branch `claude/elegant-wright-fqc9me`.

## Where it stands

| Phase | State |
|---|---|
| 1. Research and design | Done |
| 2. Detection engine | Done |
| 3. Runtime, sources, alerts, journal | Done. Live sources not yet used with a real account |
| 4. Backtester | Done. No real market data loaded yet |
| 5. Dashboard | Done |
| 6. Windows installation | Installed on the user's PC and running in simulation |
| 7. Live data | **Waiting for the user to choose a provider** |
| 8. Twelve-month backtest | Waiting for historical data |
| 9. Live alerts next to TradingView | After phase 7 |

## Tested

In the Linux build environment, 238 automated tests:
- the user's worked example, both directions, and all three entry models
- a rejection gives no entry alert; a retest alerts before the candle closes
- nothing outside 9:30-11:00, on weekends or on holidays; daylight saving
- alerts held back while prices are stale, delayed or disconnected; reconnecting; restart recovery
- risk sizing never rounds up; NO TRADE
- journal, CSV and Excel export, Discord and phone messages against fake servers
- crash and freeze recovery with real processes, single instance
- backtester accounting, no look-ahead, walk-forward
- Databento and NinjaTrader adapters against fakes; the C# bridge compiled against stand-ins
- the dashboard in Chromium on desktop and phone sizes

On the user's PC (Windows 11, Python 3.12):
- the installer, the desktop shortcut's existence and the scheduled task's settings
- updating over a running copy, which also stops it cleanly
- the app started by Task Scheduler and played a full simulated session with alerts; neither the
  notification nor the sound channel reported an error

## Not tested

- Any live feed, any real Discord, phone or Claude message, and the live news calendar
- `NqaBridge.cs` inside NinjaTrader
- On Windows: crash recovery, the test suite, waking from sleep, uninstalling, saving a key
- Whether the notifications are visible and audible to the user (needs their eyes and ears)
- The strategy itself. **There are no real performance results of any kind.**

## Next steps

1. User decides: provider, reward-to-risk handling, risk limits.
2. Enter the key on the Settings page and compare prices with TradingView before 9:30.
3. `import-data databento`, then `backtest`. Compare November 13 and December 31, 2026 with the
   user's notes, without tuning to them.
4. Tell the user what the backtest says, good or bad. Change rules only if they ask.

## Good to know

- The Claude desktop app on this PC redirects writes under AppData into its own private folder, which
  is why everything is in `C:\Users\<name>\NQAssistant`. Start the app through Task Scheduler, not
  directly from a Claude session, or it runs inside that redirection.
- `frontend` must be rebuilt (`npm run build`) after a change; `nqa/web` is committed.
- Two stray shortcuts from a first install attempt remain in the Start menu folder `NQ Assistant`. The
  PC's rules do not let Claude touch that folder; the user can delete it.
- To update the PC, run `Install.bat` from a new download. Data and settings are kept.
