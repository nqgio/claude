"""1-minute bars built from trades, plus the small indicators the rules need."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

BAR = 60


@dataclass(slots=True)
class Tick:
    ts: float      # exchange time, epoch seconds
    price: float
    size: int = 1


@dataclass(slots=True)
class Bar:
    ts: int        # open time, epoch seconds
    o: float
    h: float
    l: float
    c: float
    v: int = 0

    def add(self, t: Tick) -> None:
        if t.price > self.h:
            self.h = t.price
        if t.price < self.l:
            self.l = t.price
        self.c = t.price
        self.v += t.size

    @property
    def body(self) -> float:
        return abs(self.c - self.o)

    @property
    def rng(self) -> float:
        return self.h - self.l

    def to_list(self) -> list:
        return [self.ts, self.o, self.h, self.l, self.c, self.v]


class BarBuilder:
    """Bars are bucketed by exchange time. A bar closes on the first trade of a later minute, or by
    clock when that minute is over. A trade arriving for an already closed minute is dropped, so a
    closed bar never changes."""

    def __init__(self) -> None:
        self.cur: Bar | None = None
        self.last_closed_ts = -1
        self.late_ticks = 0

    def on_tick(self, t: Tick) -> tuple[Bar | None, bool]:
        """Returns (bar closed by this tick, whether the tick was accepted)."""
        b = int(t.ts // BAR) * BAR
        cur = self.cur
        if cur is not None and b == cur.ts:
            cur.add(t)
            return None, True
        if b <= self.last_closed_ts or (cur is not None and b < cur.ts):
            self.late_ticks += 1
            return None, False
        self.cur = Bar(b, t.price, t.price, t.price, t.price, t.size)
        if cur is not None:
            self.last_closed_ts = cur.ts
        return cur, True

    def on_clock(self, now: float) -> Bar | None:
        cur = self.cur
        if cur is not None and now >= cur.ts + BAR:
            self.cur, self.last_closed_ts = None, cur.ts
            return cur
        return None


class Atr:
    """Mean true range and mean body of closed bars."""

    def __init__(self, period: int) -> None:
        self.tr: deque[float] = deque(maxlen=period)
        self.bodies: deque[float] = deque(maxlen=20)
        self.prev_close: float | None = None

    def add(self, b: Bar) -> None:
        pc = self.prev_close
        self.tr.append(b.rng if pc is None else max(b.h, pc) - min(b.l, pc))
        self.bodies.append(b.body)
        self.prev_close = b.c

    @property
    def value(self) -> float:
        return sum(self.tr) / len(self.tr) if self.tr else 0.0

    @property
    def avg_body(self) -> float:
        return sum(self.bodies) / len(self.bodies) if self.bodies else 0.0


@dataclass(slots=True)
class Swing:
    ts: int          # bar the extreme is on
    price: float
    kind: str        # "high" / "low"
    known_ts: float  # moment it became knowable (right-hand bars closed)


def find_pivot(bars: list[Bar], k: int) -> list[Swing]:
    """Pivots confirmed by the bar that just closed: the bar k back exceeds k bars on each side.
    Never looks past the last closed bar, so a pivot is never repainted."""
    n = len(bars)
    if n < 2 * k + 1:
        return []
    i = n - 1 - k
    p, left, right = bars[i], bars[i - k:i], bars[i + 1:]
    known = bars[-1].ts + BAR
    out = []
    if all(p.h > b.h for b in left) and all(p.h >= b.h for b in right):
        out.append(Swing(p.ts, p.h, "high", known))
    if all(p.l < b.l for b in left) and all(p.l <= b.l for b in right):
        out.append(Swing(p.ts, p.l, "low", known))
    return out
