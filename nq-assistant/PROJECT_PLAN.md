# Project plan

**Goal.** A notification-only assistant for NQ/MNQ on the 1-minute chart, 9:30–11:00 AM ET, that runs
unattended on the user's Windows PC. The user executes every trade.

## Architecture

    data source ─> runtime ─> engine ─> alerts (Windows, sound, Discord, phone)
    (Databento,     health,    pure, tick-driven,   │
     NinjaTrader,   staleness, same code live,      ├─> SQLite journal, CSV/Excel
     replay,        recovery   simulated, replayed  ├─> dashboard (FastAPI, WebSocket, React)
     simulation)               and backtested       └─> optional Claude review, after the alert

- `nqa/engine.py`, `levels.py`, `risk.py`, `bars.py`: the rules. No clock, network or files.
- `nqa/runtime.py`: feeds the engine, suppresses alerts on bad data, keeps the journal.
- `nqa/providers/`: read-only data sources. A test fails if order code ever appears.
- `nqa/supervisor.py`: single instance, crash and freeze recovery.
- `nqa/backtest/`: tick replay with costs, out-of-sample and walk-forward.
- `frontend/`: dashboard source, built into `nqa/web`.
- `windows/`: installer, uninstaller, icon, NinjaTrader bridge.

## Rules that must not change

1. No code that can place, change or cancel orders. No brokerage trading permissions.
2. Strategy rules change only when the user asks, never to improve a backtest.
3. New entry requirements are explained first and ship switched off.
4. No alerts from stale, delayed or disconnected prices, or outside the window.
5. Simulated, hypothetical and real results are kept apart and labelled.
6. Contracts are never rounded up past the risk limit.
7. Keys only in Windows Credential Manager.
8. The user's example dates are for understanding only, never used in code or tuning.

## Phases

1. Research and design
2. Detection engine and tests
3. Runtime, data sources, alerts, journal
4. Backtester
5. Dashboard
6. Windows installation and checks on the user's PC
7. Live data, once the user picks a provider
8. Backtest on at least 12 months of real trades
9. A few weeks of live alerts next to TradingView before relying on them

[PROGRESS.md](PROGRESS.md) tracks where this stands.
