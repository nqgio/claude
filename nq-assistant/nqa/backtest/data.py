"""Historical data for backtests. Two qualities, never mixed up:
ticks - real trade order inside each minute, so intrabar rules can be tested;
bars  - 1-minute OHLC only, where the order inside a bar is unknown."""
from __future__ import annotations

import csv
import gzip
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from ..bars import BAR, Bar, Tick
from ..config import data_dir
from ..contracts import raw_symbol
from ..tickfile import read_bars, read_ticks, write_bars
from ..timeutil import ET, closed_reason, et_ts, trade_date


def root_dir(root: str, base: Path | None = None) -> Path:
    return (base or data_dir()) / "history" / root


@dataclass
class Day:
    d: date
    context: list[Bar]                      # closed bars before 09:30, several sessions
    ticks: list[Tick] = field(default_factory=list)
    bars: list[Bar] = field(default_factory=list)   # session bars, only when there are no ticks

    @property
    def quality(self) -> str:
        return "ticks" if self.ticks else "bars"


def thin(ticks) -> list[Tick]:
    """Drop repeats of the same price within a second. No price ever traded is lost."""
    out: list[Tick] = []
    for t in ticks:
        if out and t.price == out[-1].price and t.ts - out[-1].ts < 1 and \
                t.ts // BAR == out[-1].ts // BAR:
            continue
        out.append(t)
    return out


def available(root: str, base: Path | None = None) -> list[tuple[date, str]]:
    """(date, quality) for every session that can be tested."""
    folder = root_dir(root, base)
    out = {date.fromisoformat(p.name[:10]): "ticks" for p in (folder / "ticks").glob("*.csv.gz")}
    for p in (folder / "bars").glob("*.csv"):
        count: dict[date, int] = {}
        for b in read_bars(p):
            d = trade_date(b.ts)
            if et_ts(d, "09:30") <= b.ts < et_ts(d, "11:00"):
                count[d] = count.get(d, 0) + 1
        for d, n in count.items():
            if n >= 80 and p.stem in (raw_symbol(root, d), "continuous"):
                out.setdefault(d, "bars")
    return sorted((d, q) for d, q in out.items() if not closed_reason(d))


_bars_cache: dict[Path, list[Bar]] = {}


def load_day(root: str, d: date, base: Path | None = None) -> Day:
    folder = root_dir(root, base)
    p = folder / "bars" / f"{raw_symbol(root, d)}.csv"
    if not p.exists():
        p = folder / "bars" / "continuous.csv"
    if p not in _bars_cache:
        _bars_cache[p] = read_bars(p) if p.exists() else []
    lo, opening, end = et_ts(d - timedelta(days=6), "18:00"), et_ts(d, "09:30"), et_ts(d, "12:05")
    bars = _bars_cache[p]
    context = [b for b in bars if lo <= b.ts < opening]
    tf = folder / "ticks" / f"{d}.csv.gz"
    if tf.exists():
        return Day(d, context, thin(t for t in read_ticks(tf) if opening <= t.ts < end))
    return Day(d, context, bars=[b for b in bars if opening <= b.ts < end])


def bar_path(b: Bar, high_first: bool) -> list[Tick]:
    """One possible route through a bar, a tick at a time. Only used to bound the truth."""
    pts = [b.o, b.h, b.l, b.c] if high_first else [b.o, b.l, b.h, b.c]
    px = [b.o]
    for a, z in zip(pts, pts[1:]):
        n = round(abs(z - a) / 0.25)
        px += [a + (z - a) * i / n for i in range(1, n + 1)]
    return [Tick(b.ts + 59.9 * i / len(px), p) for i, p in enumerate(px)]


# ------------------------------------------------------------------------------------- import
def import_bars_csv(path: Path, root: str, base: Path | None = None) -> int:
    """A 1-minute OHLCV export, for example TradingView's "Export chart data"."""
    out: dict[int, Bar] = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            r = {k.strip().lower(): v for k, v in row.items() if k}
            raw = r.get("time") or r.get("timestamp") or r.get("date")
            try:
                ts = float(raw)
                ts = ts / 1000 if ts > 1e11 else ts
            except ValueError:
                dt = datetime.fromisoformat(raw)
                ts = (dt if dt.tzinfo else dt.replace(tzinfo=ET)).timestamp()
            out[int(ts // BAR * BAR)] = Bar(int(ts // BAR * BAR), *(float(r[k]) for k in (
                "open", "high", "low", "close")), int(float(r.get("volume") or 0)))
    bars = [out[k] for k in sorted(out)]
    steps = sorted(b.ts - a.ts for a, b in zip(bars, bars[1:]))
    if not steps or steps[len(steps) // 2] != BAR:
        raise ValueError("This is not a 1-minute chart export")
    dest = root_dir(root, base) / "bars" / "continuous.csv"
    if dest.exists():
        out = {b.ts: b for b in read_bars(dest)} | out
        bars = [out[k] for k in sorted(out)]
    write_bars(dest, bars)
    return len(bars)


def import_recorded(root: str) -> int:
    """Use the sessions this app recorded live."""
    n, folder = 0, root_dir(root)
    (folder / "ticks").mkdir(parents=True, exist_ok=True)
    for p in (data_dir() / "ticks").glob(f"*_{root}.csv.gz"):
        d = p.name[:10]
        bars, dest = data_dir() / "bars" / f"{d}_{root}.csv", folder / "ticks" / f"{d}.csv.gz"
        if bars.exists() and not dest.exists():
            dest.write_bytes(p.read_bytes())
            sym = folder / "bars" / f"{raw_symbol(root, date.fromisoformat(d))}.csv"
            old = {b.ts: b for b in read_bars(sym)} if sym.exists() else {}
            old |= {b.ts: b for b in read_bars(bars)}
            write_bars(sym, [old[k] for k in sorted(old)])
            n += 1
    return n


def databento_plan(root: str, start: date, end: date) -> list[dict]:
    """The requests for a period: trades 09:29-12:05 ET per day, 1-minute bars per contract."""
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    days = [d for d in days if not closed_reason(d)]
    out = [{"schema": "trades", "symbol": raw_symbol(root, d), "start": et_ts(d, "09:29"),
            "end": et_ts(d, "12:05"), "day": d} for d in days]
    by: dict[str, list[date]] = {}
    for d in days:
        by.setdefault(raw_symbol(root, d), []).append(d)
    out += [{"schema": "ohlcv-1m", "symbol": s, "start": et_ts(v[0] - timedelta(days=7), "18:00"),
             "end": et_ts(v[-1], "17:00"), "day": None} for s, v in by.items()]
    return out


def databento_download(key: str, root: str, start: date, end: date, confirm) -> None:
    import databento as db
    h, folder = db.Historical(key), root_dir(root)
    plan = [r for r in databento_plan(root, start, end) if r["day"] is None or not (
        folder / "ticks" / f"{r['day']}.csv.gz").exists()]
    args = lambda r: dict(dataset="GLBX.MDP3", schema=r["schema"], symbols=[r["symbol"]],  # noqa: E731
                          stype_in="raw_symbol", start=int(r["start"] * 1e9),
                          end=int(r["end"] * 1e9))
    total = sum(h.metadata.get_cost(**args(r)) for r in plan)
    if not confirm(f"{len(plan)} requests, Databento quotes ${total:,.2f} at pay-as-you-go rates "
                   "(your plan may already include it)."):
        return
    (folder / "ticks").mkdir(parents=True, exist_ok=True)
    for i, r in enumerate(plan, 1):
        store = h.timeseries.get_range(**args(r))
        if r["day"]:
            tmp = folder / "ticks" / f"{r['day']}.part"
            with gzip.open(tmp, "wt") as f:
                for t in store:
                    f.write(f"{t.ts_event / 1e9:.6f},{t.price * 1e-9:.2f},{t.size}\n")
            tmp.rename(folder / "ticks" / f"{r['day']}.csv.gz")
        else:
            write_bars(folder / "bars" / f"{r['symbol']}.csv", [
                Bar(b.ts_event // 10**9, b.open * 1e-9, b.high * 1e-9, b.low * 1e-9, b.close * 1e-9,
                    b.volume) for b in store])
        print(f"  {i}/{len(plan)} {r['schema']} {r['day'] or r['symbol']}", flush=True)
