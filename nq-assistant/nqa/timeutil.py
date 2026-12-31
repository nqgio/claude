"""Eastern-time helpers, trading dates and the US market calendar."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def et(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, ET)


@lru_cache(maxsize=4096)
def et_ts(d: date, hhmm: str) -> float:
    """Epoch seconds of HH:MM Eastern on calendar date d (correct across DST)."""
    h, m = map(int, hhmm.split(":"))
    return datetime(d.year, d.month, d.day, h, m, tzinfo=ET).timestamp()


@lru_cache(maxsize=200_000)
def _trade_date_hour(hour_bucket: int) -> date:
    return (et(hour_bucket * 3600) + timedelta(hours=6)).date()


def trade_date(ts: float) -> date:
    """CME trading date: the session opening 18:00 ET belongs to the next calendar date."""
    return _trade_date_hour(int(ts // 3600))


def window_ts(td: date, start: str, end: str) -> tuple[float, float]:
    """A session window on trading date td. Times from 18:00 on belong to the evening before;
    an end of 00:00 means midnight."""
    def at(hhmm: str) -> float:
        return et_ts(td - timedelta(days=1), hhmm) if hhmm >= "18:00" else et_ts(td, hhmm)
    a, b = at(start), at(end)
    return a, (b if b > a else b + 86400)


def _nth(y: int, m: int, wd: int, n: int) -> date:
    d = date(y, m, 1)
    return d + timedelta(days=(wd - d.weekday()) % 7 + 7 * (n - 1))


def _easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mo, day = divmod(h + l - 7 * m + 114, 31)
    return date(y, mo, day + 1)


def _observed(d: date, saturday_ok: bool = True) -> date | None:
    if d.weekday() == 5:
        return d - timedelta(days=1) if saturday_ok else None
    return d + timedelta(days=1) if d.weekday() == 6 else d


@lru_cache(maxsize=64)
def us_market_holidays(y: int) -> dict[date, str]:
    """Days the US cash equity market is closed, so there is no 09:30 New York open."""
    last_may = date(y, 5, 31)
    out = {
        _nth(y, 1, 0, 3): "Martin Luther King Jr. Day",
        _nth(y, 2, 0, 3): "Presidents' Day",
        _easter(y) - timedelta(days=2): "Good Friday",
        last_may - timedelta(days=last_may.weekday()): "Memorial Day",
        _observed(date(y, 6, 19)): "Juneteenth",
        _observed(date(y, 7, 4)): "Independence Day",
        _nth(y, 9, 0, 1): "Labor Day",
        _nth(y, 11, 3, 4): "Thanksgiving",
        _observed(date(y, 12, 25)): "Christmas",
    }
    if ny := _observed(date(y, 1, 1), saturday_ok=False):
        out[ny] = "New Year's Day"
    return out


def closed_reason(d: date, extra: list[str] | tuple = ()) -> str | None:
    if d.weekday() >= 5:
        return "Weekend"
    if d.isoformat() in extra:
        return "Closed (your settings)"
    return us_market_holidays(d.year).get(d)


def next_session_date(d: date, extra: list[str] | tuple = ()) -> date:
    while closed_reason(d, extra):
        d += timedelta(days=1)
    return d


def now_utc() -> float:
    return datetime.now(timezone.utc).timestamp()


def fmt_et(ts: float, seconds: bool = True) -> str:
    d = et(ts)
    return d.strftime("%I:%M:%S %p ET" if seconds else "%I:%M %p ET").lstrip("0")


__all__ = ["ET", "et", "et_ts", "trade_date", "window_ts", "closed_reason", "us_market_holidays",
           "next_session_date", "now_utc", "fmt_et", "time"]
