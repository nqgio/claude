"""Synthetic market. Prices are invented; results from it say nothing about the strategy."""
from __future__ import annotations

import asyncio
import math
import random
import time
from datetime import date, timedelta

from ..bars import BAR, Bar, Tick
from ..timeutil import et_ts, next_session_date
from .base import Provider

T = 0.25
# (minutes, target as a multiple of the leg, noise). 0 = sweep extreme, -1 = displacement extreme.
SETUP = [(3, -0.30, .7), (1.2, 0.0, .8), (1.1, -0.24, .6), (4.0, -1.0, .9), (2.6, -0.40, .5),
         (0.9, -0.56, .4), (1.5, -0.72, .5), (1.3, -0.35, .3), (1.2, -0.62, .4), (6, -1.9, 1.2),
         (6, -1.55, 1.3)]
FAILED = [(3, -0.30, .7), (1.2, 0.0, .8), (1.1, -0.24, .6), (4.0, -1.0, .9), (3.0, -0.18, .8),
          (4, 0.35, 1.0)]


class Path:
    """A noisy path through waypoints, one trade at a time."""

    def __init__(self, seed: int, px: float) -> None:
        self.r, self.px = random.Random(seed), px

    def leg(self, t0: float, minutes: float, target: float, noise: float) -> list[Tick]:
        n = max(8, int(minutes * 150))
        out, p0, dev = [], self.px, 0.0
        for i in range(1, n + 1):
            f = i / n
            dev += self.r.gauss(0, noise)
            bridge = dev * math.sqrt(max(0.0, 1 - f)) * 0.75     # noise fades into the waypoint
            p = round((p0 + (target - p0) * f + bridge) / T) * T
            out.append(Tick(t0 + minutes * 60 * i / n, p, self.r.choice((1, 1, 1, 2, 3, 5, 10))))
        self.px = out[-1].price
        return out


def history(d: date, seed: int, base: float) -> list[Bar]:
    """Two earlier trading days and the overnight session up to 09:29, as closed bars."""
    r, out, px = random.Random(seed), [], base
    days, x = [d], d
    while len(days) < 3:
        x -= timedelta(days=1)
        if x.weekday() < 5:
            days.append(x)
    for day in reversed(days):
        start = et_ts(day - timedelta(days=1), "18:00")
        end = et_ts(day, "09:30") if day == d else et_ts(day, "17:00")
        for ts in range(int(start), int(end), BAR):
            hour = (ts - start) / 3600
            vol = 14 if 15.5 <= hour <= 22 else 6 if hour > 8 else 4
            o = px
            c = o + r.gauss((base - o) * 0.004, vol * 0.8)
            h, l = max(o, c) + abs(r.gauss(0, vol * .5)), min(o, c) - abs(r.gauss(0, vol * .5))
            o, h, l, c = (round(v / T) * T for v in (o, h, l, c))
            out.append(Bar(ts, o, h, l, c, int(vol * r.uniform(20, 60))))
            px = c
    return out


def session(d: date, scenario: str, seed: int, hist: list[Bar]) -> list[Tick]:
    """Trades from 09:30 to 11:05."""
    p, out = Path(seed, hist[-1].c), []
    t, end = et_ts(d, "09:30"), et_ts(d, "11:05")
    pm = [b for b in hist if b.ts >= et_ts(d, "04:00")]
    hi, lo = max(b.h for b in pm), min(b.l for b in pm)

    def play(shape: list, s: int) -> None:
        nonlocal t
        leg = p.r.uniform(85, 125)
        edge = max([hi, *(k.price for k in out[-9000:])]) if s > 0 else \
            min([lo, *(k.price for k in out[-9000:])])
        top = edge + s * p.r.uniform(8, 16)      # how far beyond the liquidity it pokes
        gap = abs(top - p.px)
        if gap > leg * 0.5:                      # walk to the level first
            seg = p.leg(t, gap / 22, top - s * leg * 0.4, .8)
            out.extend(seg)
            t = seg[-1].ts
        for minutes, k, noise in shape:
            seg = p.leg(t, minutes, round((top + s * k * leg) / T) * T, noise)
            out.extend(seg)
            t = seg[-1].ts

    def chop(minutes: float) -> None:
        nonlocal t
        mid, stop = p.px, t + minutes * 60
        while t < stop:                          # short, overlapping swings that go nowhere
            seg = p.leg(t, p.r.uniform(.2, .7), mid + p.r.uniform(-8, 8), 1.0)
            out.extend(seg)
            t = seg[-1].ts

    plans = {"short": [(SETUP, 1)], "long": [(SETUP, -1)], "choppy": [],
             "mixed": [(SETUP, 1), (FAILED, -1), (SETUP, -1)]}
    chop(3)
    for shape, s in plans[scenario]:
        play(shape, s)
        chop(4)
    while t < end:
        chop(5)
    return [k for k in out if k.ts < end]


class SimulationProvider(Provider):
    name, run_kind = "simulation", "SIM"

    def __init__(self, cfg, symbol, day: date | None = None, seed: int | None = None) -> None:
        super().__init__(cfg, symbol)
        self.day = day or next_session_date(date.today())
        self.seed = random.randrange(1 << 30) if seed is None else seed
        self.speed = cfg.data.sim_speed
        self._now = et_ts(self.day, "09:29")
        self._silent_until = 0.0

    def clock(self) -> float:
        return self._now

    def pause(self, seconds: float) -> bool:
        self._silent_until = time.monotonic() + seconds
        return True

    async def run(self, sink, resume_from) -> None:
        hist = history(self.day, self.seed, 27700.0)
        sink.on_history(hist)
        ticks = session(self.day, self.cfg.data.sim_scenario, self.seed, hist)
        sink.on_connected(f"Simulated {self.symbol}, scenario '{self.cfg.data.sim_scenario}'")
        await self._stream(sink, ticks, et_ts(self.day, "09:29") + 45)

    async def _stream(self, sink, ticks: list[Tick], start: float) -> None:
        self._now, i, last = start, 0, time.monotonic()
        while i < len(ticks):
            await asyncio.sleep(0.02)
            now = time.monotonic()
            self._now, last = self._now + (now - last) * self.speed, now
            j = i
            while j < len(ticks) and ticks[j].ts <= self._now:
                j += 1
            if now < self._silent_until:
                i = j                       # these trades are lost, as in a real outage
                continue
            if j > i:
                sink.on_ticks(ticks[i:j])
                i = j
