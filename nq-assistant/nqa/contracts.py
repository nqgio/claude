"""CME contract specifications and front-month selection."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .timeutil import _nth

TICK = 0.25


@dataclass(frozen=True)
class Spec:
    root: str
    name: str
    point_value: float   # dollars per index point per contract

    @property
    def tick_value(self) -> float:
        return self.point_value * TICK


# CME: NQ = $20 x index, MNQ = $2 x index, both 0.25-point minimum tick ($5.00 / $0.50).
SPECS = {"NQ": Spec("NQ", "E-mini Nasdaq-100", 20.0), "MNQ": Spec("MNQ", "Micro E-mini Nasdaq-100", 2.0)}
_CODES = {3: "H", 6: "M", 9: "U", 12: "Z"}


def front_month(d: date) -> tuple[int, int]:
    """(year, month). Rolls on the Monday before the third-Friday expiry, when volume moves."""
    for y in (d.year, d.year + 1):
        for m in _CODES:
            if d < _nth(y, m, 4, 3) - timedelta(days=4):
                return y, m
    raise AssertionError("unreachable")


def raw_symbol(root: str, d: date) -> str:
    """CME short form, e.g. MNQH7."""
    y, m = front_month(d)
    return f"{root}{_CODES[m]}{y % 10}"


def display_symbol(root: str, d: date) -> str:
    """TradingView form, e.g. MNQH2027."""
    y, m = front_month(d)
    return f"{root}{_CODES[m]}{y}"


def round_tick(p: float) -> float:
    return round(p / TICK) * TICK
