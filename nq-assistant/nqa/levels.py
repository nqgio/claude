"""Liquidity levels: previous day, Asia, London, premarket, swing and equal highs/lows.

A level becomes usable only once it is complete (`known_ts`). The first trade through it either
turns into a sweep (engine) or simply consumes it; a consumed level is not reused.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date

from .bars import BAR, Bar, Swing, find_pivot
from .config import SessionCfg, StrategyCfg
from .timeutil import et_ts, trade_date, window_ts

RANK = {"prev_day": 5, "equal": 4, "london": 4, "asia": 4, "premarket": 4, "swing": 2}
NAMES = {"prev_day": "Previous day", "asia": "Asian", "london": "London", "premarket": "Premarket",
         "swing": "Swing", "equal": "Equal"}
MIN_DAY_BARS = {"globex": 200, "rth": 100}


@dataclass
class Level:
    id: str
    kind: str
    side: str           # "high" = buy-side liquidity above, "low" = sell-side liquidity below
    price: float
    known_ts: float
    origin_ts: int      # bar that made it
    status: str = "active"   # active | breached | swept | broken | taken
    taken_ts: float | None = None

    @property
    def label(self) -> str:
        return f"{NAMES[self.kind]} {'high' if self.side == 'high' else 'low'}" + \
               ("s" if self.kind == "equal" else "")

    @property
    def rank(self) -> int:
        return RANK[self.kind]

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "side": self.side, "price": self.price,
                "label": self.label, "status": self.status, "origin_ts": self.origin_ts}


@dataclass
class _Range:
    h: float = float("-inf")
    l: float = float("inf")
    h_ts: int = 0
    l_ts: int = 0
    n: int = 0

    def add(self, b: Bar) -> None:
        self.n += 1
        if b.h > self.h:
            self.h, self.h_ts = b.h, b.ts
        if b.l < self.l:
            self.l, self.l_ts = b.l, b.ts


@dataclass
class LevelBook:
    sess: SessionCfg
    strat: StrategyCfg
    levels: dict[str, Level] = field(default_factory=dict)
    td: date | None = None

    def __post_init__(self) -> None:
        self._days: dict[date, _Range] = {}
        self._ranges: dict[str, _Range] = {}
        self._windows: dict[str, tuple[float, float]] = {}
        self._done: set[str] = set()
        self._pivots: list[Swing] = []
        self._recent: deque[Bar] = deque(maxlen=2 * self.strat.liquidity_swing_strength + 1)
        self._bars: list[Bar] = []
        self.next_up = float("inf")
        self.next_dn = float("-inf")

    # ---- lifecycle -----------------------------------------------------------------------
    def _new_day(self, td: date) -> None:
        self.td = td
        self.levels.clear()
        self._pivots.clear()
        self._recent.clear()
        self._bars.clear()
        self._done.clear()
        s = self.sess
        self._ranges = {k: _Range() for k in ("asia", "london", "premarket")}
        self._windows = {"asia": window_ts(td, s.asia_start, s.asia_end),
                         "london": window_ts(td, s.london_start, s.london_end),
                         "premarket": window_ts(td, s.premarket_start, s.premarket_end)}
        need = MIN_DAY_BARS[s.prev_day_basis]
        prev = [d for d, r in self._days.items() if d < td and r.n >= need]
        if prev and self.strat.use_prev_day:
            r = self._days[max(prev)]
            start = window_ts(td, "18:00", "17:00")[0]
            self._add("prev_day", "high", r.h, start, r.h_ts)
            self._add("prev_day", "low", r.l, start, r.l_ts)
        for d in sorted(self._days)[:-8]:
            del self._days[d]
        self._refresh()

    def on_time(self, ts: float) -> None:
        """Roll the trading day and finalise sessions that have ended by ts."""
        td = trade_date(ts)
        if td != self.td:
            self._new_day(td)
        for name, (_, end) in self._windows.items():
            if name not in self._done and ts >= end:
                self._done.add(name)
                r = self._ranges[name]
                if r.n and getattr(self.strat, f"use_{name}"):
                    self._add(name, "high", r.h, end, r.h_ts)
                    self._add(name, "low", r.l, end, r.l_ts)
                    # Bars between the window end and now cannot exist here: on_time runs per bar.
                    self._refresh()

    def on_bar(self, b: Bar) -> None:
        """Feed a closed bar."""
        self.on_time(b.ts)
        day = self._days.setdefault(self.td, _Range())
        if self.sess.prev_day_basis == "globex" or \
                et_ts(self.td, "09:30") <= b.ts < et_ts(self.td, "16:15"):
            day.add(b)
        for name, (a, z) in self._windows.items():
            if a <= b.ts < z:
                self._ranges[name].add(b)
        self._bars.append(b)
        self._recent.append(b)
        for sw in find_pivot(list(self._recent), self.strat.liquidity_swing_strength):
            self._on_pivot(sw)
        self.on_time(b.ts + BAR)

    def _on_pivot(self, sw: Swing) -> None:
        tol, hi = self.strat.equal_level_tolerance, sw.kind == "high"
        twin = None
        for p in reversed(self._pivots):
            if p.kind != sw.kind or abs(p.price - sw.price) > tol:
                continue
            between = [b for b in self._bars if p.ts < b.ts < sw.ts]
            if hi and all(b.h <= max(p.price, sw.price) for b in between) or \
                    not hi and all(b.l >= min(p.price, sw.price) for b in between):
                twin = p
                break
        self._pivots.append(sw)
        if twin and self.strat.use_equal_levels:
            for lv in list(self.levels.values()):   # the pair replaces its single swing
                if lv.kind in ("swing", "equal") and lv.side == sw.kind and lv.status == "active" \
                        and abs(lv.price - sw.price) <= tol:
                    del self.levels[lv.id]
            price = max(twin.price, sw.price) if hi else min(twin.price, sw.price)
            self._add("equal", sw.kind, price, sw.known_ts, sw.ts)
        elif self.strat.use_swings:
            self.add_swing(sw.kind, sw.price, sw.known_ts, sw.ts)
        self._refresh()

    def add_swing(self, side: str, price: float, known_ts: float, origin_ts: int) -> None:
        if any(l.side == side and l.price == price and l.status == "active"
               for l in self.levels.values()):
            return
        self._add("swing", side, price, known_ts, origin_ts)
        self._refresh()

    def _add(self, kind: str, side: str, price: float, known: float, origin: int) -> None:
        lid = f"{kind}:{side}:{origin}"
        self.levels[lid] = Level(lid, kind, side, price, known, origin)

    # ---- queries -------------------------------------------------------------------------
    def _refresh(self) -> None:
        act = [l for l in self.levels.values() if l.status == "active"]
        self.next_up = min((l.price for l in act if l.side == "high"), default=float("inf"))
        self.next_dn = max((l.price for l in act if l.side == "low"), default=float("-inf"))

    def breach(self, side: str, price: float, margin: float, ts: float, status: str) -> list[Level]:
        """Mark every active level that `price` has traded through and return them."""
        s = 1 if side == "high" else -1
        hit = [l for l in self.levels.values() if l.side == side and l.status == "active"
               and s * price >= s * l.price + margin]
        for l in hit:
            l.status, l.taken_ts = status, ts
        if hit:
            self._refresh()
        return hit

    def next_beyond(self, side: str, price: float, min_gap: float = 0.25) -> Level | None:
        """Nearest untouched level further out than price on the given side."""
        s = 1 if side == "high" else -1
        c = [l for l in self.levels.values() if l.side == side and l.status == "active"
             and s * l.price >= s * price + min_gap]
        return min(c, key=lambda l: (abs(l.price - price), -l.rank), default=None)

    def provisional(self) -> list[dict]:
        """Sessions still forming, for display only."""
        out = []
        for name, r in self._ranges.items():
            if name not in self._done and r.n:
                for side, p, t in (("high", r.h, r.h_ts), ("low", r.l, r.l_ts)):
                    d = Level(f"{name}:{side}:forming", name, side, p, 0, t, "forming").to_dict()
                    out.append(d)
        return out
