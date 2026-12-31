"""Replays a recorded day through the live pipeline at any speed."""
from __future__ import annotations

from pathlib import Path

from ..config import data_dir
from ..tickfile import read_bars, read_ticks
from ..timeutil import trade_date
from .base import ProviderError
from .simulation import SimulationProvider


class ReplayProvider(SimulationProvider):
    name, run_kind = "replay", "REPLAY"

    def __init__(self, cfg, symbol) -> None:
        f = cfg.data.replay_file
        self.path = (data_dir() / "ticks" / f) if f and not Path(f).is_absolute() else Path(f or ".")
        if not f or not self.path.is_file():
            raise ProviderError(f"Replay file not found: {self.path}")
        first = next(iter(read_ticks(self.path)), None)
        if first is None:
            raise ProviderError(f"No trades in {self.path.name}")
        super().__init__(cfg, symbol, day=trade_date(first.ts), seed=0)
        self.speed = cfg.data.replay_speed
        self._now = first.ts

    async def run(self, sink, resume_from) -> None:
        name = self.path.name.removesuffix(".gz").removesuffix(".csv")
        bars = self.path.parent.parent / "bars" / f"{name}.csv"
        if bars.exists():
            sink.on_history(read_bars(bars))
        ticks = list(read_ticks(self.path))
        sink.on_connected(f"Replaying {self.path.name}")
        await self._stream(sink, ticks, ticks[0].ts - 1)
