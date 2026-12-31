import math
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nqa.bars import Bar, Tick  # noqa: E402
from nqa.config import Settings  # noqa: E402
from nqa.engine import Engine  # noqa: E402
from nqa.timeutil import et_ts  # noqa: E402

DAY = date(2026, 12, 30)      # an ordinary Wednesday


@pytest.fixture(autouse=True)
def _tmp_data(tmp_path, monkeypatch):
    monkeypatch.setenv("NQA_DATA_DIR", str(tmp_path / "data"))


def at(hhmm: str, d: date = DAY) -> float:
    return et_ts(d, hhmm)


def premarket(d: date = DAY, mid=27670.0, amp=22.0, high=27700.0, low=27560.0, flip=False):
    """Overnight bars: a quiet range whose premarket high is `high` and low is `low`."""
    out, start, end = [], et_ts(date.fromordinal(d.toordinal() - 1), "18:00"), et_ts(d, "09:30")
    prev = mid
    for i, ts in enumerate(range(int(start), int(end), 60)):
        c = mid + amp * math.sin(i / 7)
        o = prev
        h, l = max(o, c) + 3, min(o, c) - 3
        if ts == et_ts(d, "08:00"):
            h = high
        if ts == et_ts(d, "04:30"):
            l = low
        out.append(Bar(ts, o, h, l, c, 100))
        prev = c
    return out


def ticks(hhmm: str, bars: list[list[float]], d: date = DAY):
    """One list of prices per 1-minute candle, spread evenly inside it."""
    t0 = et_ts(d, hhmm)
    return [Tick(t0 + 60 * i + 60 * j / len(px), p, 1)
            for i, px in enumerate(bars) for j, p in enumerate(px)]


# Sweep of the 27,700 premarket high to 27,720, then displacement to 27,628 (section 8 numbers).
SWEEP = [27690, 27698, 27701, 27710, 27720, 27712, 27700, 27692]
DISP = [[27692, 27685, 27676, 27668, 27662], [27662, 27650, 27638, 27628, 27636]]
PULLBACK = [27636, 27645, 27652, 27660]
CANDLE1 = [27660, 27668, 27674, 27680, 27685, 27680, 27672, 27670]
LEADIN = [SWEEP, *DISP, PULLBACK]     # 09:30, 09:31, 09:32, 09:33  (candle 1 = 09:34)


class Rig:
    def __init__(self, cfg: Settings | None = None, **pm):
        self.cfg = cfg or Settings()
        self.events = []
        self.e = Engine(self.cfg, self.events.append)
        self.e.warmup(premarket(**pm))

    def feed(self, tks):
        for t in tks:
            self.e.on_tick(t)
        return self

    def play(self, hhmm, bars, **kw):
        return self.feed(ticks(hhmm, bars, **kw))

    def kinds(self, *only):
        """Event kinds in order; setups blocked by bias are never announced, so they are skipped."""
        return [e.kind for e in self.events
                if (not only or e.kind in only) and not e.data.get("blocked")]

    def one(self, kind):
        found = [e for e in self.events if e.kind == kind]
        assert len(found) == 1, f"expected one {kind}, got {self.kinds()}"
        return found[0]


@pytest.fixture
def rig():
    return Rig
