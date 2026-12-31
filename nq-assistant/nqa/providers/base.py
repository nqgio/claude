"""Market data providers. They only ever read prices; none has any order capability."""
from __future__ import annotations

import math
from typing import Protocol

from ..bars import BAR, Bar, Tick
from ..config import Settings
from ..timeutil import et_ts, now_utc, trade_date


class Sink(Protocol):
    """What a provider reports to. All methods are called on the app's event loop."""
    def on_history(self, bars: list[Bar]) -> None: ...
    def on_ticks(self, ticks: list[Tick]) -> None: ...
    def on_connected(self, detail: str) -> None: ...
    def on_heartbeat(self) -> None: ...
    def on_gap(self, detail: str) -> None: ...


class ProviderError(Exception):
    """A problem the user must fix (bad key, missing file). Not retried quickly."""


def split_history(cfg: Settings, bars: list[Bar], ticks_from: float) -> tuple[list[Bar], float]:
    """Where bars stop and trades take over. After a mid-session start the session itself must be
    rebuilt from trades, because the order of events inside a bar decides the signals."""
    now = now_utc()
    opening = et_ts(trade_date(now), cfg.session.signal_start)
    cut = bars[-1].ts + BAR if bars else ticks_from
    if now >= opening:
        cut = min(cut, opening)
    if ticks_from > cut:                    # trades start later: begin on the next full minute
        cut = math.ceil(ticks_from / BAR) * BAR
    return [b for b in bars if b.ts + BAR <= cut], cut - 1e-6


class Provider:
    name = "base"
    run_kind = "LIVE"          # LIVE | SIM | REPLAY
    #: provider can resend trades from an exact moment, so a reconnect leaves no hole
    exact_resume = False

    def __init__(self, cfg: Settings, symbol: str) -> None:
        self.cfg, self.symbol = cfg, symbol

    async def run(self, sink: Sink, resume_from: float | None) -> None:
        """Stream until the feed ends (return) or fails (raise). `resume_from` is the time of the
        last trade already processed today."""
        raise NotImplementedError

    def clock(self) -> float | None:
        """Simulated time, or None when the wall clock applies."""
        return None

    def pause(self, seconds: float) -> bool:
        """Simulation only: go silent, to demonstrate stale-data handling."""
        return False


def make_provider(cfg: Settings, symbol: str) -> Provider:
    p = cfg.data.provider
    if p == "databento":
        from .databento_live import DatabentoProvider
        return DatabentoProvider(cfg, symbol)
    if p == "ninjatrader":
        from .ninjatrader import NinjaTraderProvider
        return NinjaTraderProvider(cfg, symbol)
    if p == "replay":
        from .replay import ReplayProvider
        return ReplayProvider(cfg, symbol)
    from .simulation import SimulationProvider
    return SimulationProvider(cfg, symbol)
