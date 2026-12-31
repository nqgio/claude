"""Runs the live engine over historical sessions."""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from ..config import Settings
from ..contracts import SPECS
from ..engine import Engine
from ..risk import DayState
from ..timeutil import et
from .data import Day, bar_path, load_day


@dataclass(frozen=True)
class Costs:
    slip_points: float = 0.5        # adverse, on every market fill (entry, stop, time exit)
    delay_s: float = 3.0            # seconds from alert to your fill, because you trade by hand


@dataclass
class Trade:
    date: str
    setup: str
    direction: str
    model: str
    ts: float
    time: str
    signal: float
    entry: float
    stop: float
    target: float
    exit: float
    outcome: str
    risk: float
    points: float
    r: float
    net: float              # dollars for one contract after commission
    mfe: float
    mae: float
    minutes: float
    tp1_hit: bool
    ambiguous: bool = False


@dataclass
class DayResult:
    date: str
    quality: str
    trades: list[Trade]
    setups: int = 0
    armed: int = 0
    signals: int = 0
    missed: int = 0         # price ran away before a manual fill was possible
    too_big: int = 0        # one contract exceeded the risk limit
    skipped: int = 0        # already in a trade, or daily trade limit reached


def _once(cfg: Settings, day: Day, ticks, costs: Costs, exact: bool) -> DayResult:
    signals, counts = [], {"developing": 0, "armed": 0}

    def on(ev):
        if ev.kind in counts:
            counts[ev.kind] += 1
        elif ev.kind == "entry":
            signals.append(eng.signaled[-1])

    eng = Engine(cfg, on, DayState)
    eng.sim_opts = {"slip": costs.slip_points, "delay_s": costs.delay_s if exact else 0.0}
    eng.warmup(day.context)
    last = None
    for t in ticks:
        eng.on_tick(t)
        last = t
    res = DayResult(str(day.d), day.quality, [], counts["developing"], counts["armed"], len(signals))
    if last is None:
        return res
    pv, comm = SPECS[cfg.risk.instrument].point_value, 2 * cfg.risk.commission_per_side
    free_at, taken = 0.0, 0
    for st in signals:
        tr = st.signal
        sim, plan = tr.sim, tr.plan
        sim.close(last.price, last.ts, "time")
        if plan.no_trade:
            res.too_big += 1
        elif tr.ts < free_at or taken >= cfg.risk.max_trades_per_day:
            res.skipped += 1
        elif sim.outcome == "missed":
            res.missed += 1
        else:
            taken, free_at = taken + 1, sim.exit_time
            risk = abs(plan.stop - sim.entry)
            res.trades.append(Trade(
                str(day.d), st.id, st.direction, tr.model, tr.ts, et(tr.ts).strftime("%H:%M:%S"),
                tr.price, sim.entry, plan.stop, sim.target, sim.exit, sim.outcome, risk, sim.points,
                sim.points / risk if risk > 0 else 0.0, sim.points * pv - comm, sim.mfe, sim.mae,
                (sim.exit_time - sim.entry_ts) / 60, sim.tp1_hit))
    return res


def run_day(cfg: Settings, day: Day, costs: Costs) -> DayResult:
    if day.quality == "ticks":
        return _once(cfg, day, day.ticks, costs, True)
    # Only bars: walk both possible orders. Where they disagree the truth is unknown, so the trade
    # is marked ambiguous and scored at the worse of the two.
    a, b = (_once(cfg, day, (t for x in day.bars for t in bar_path(x, hf)), costs, False)
            for hf in (True, False))
    pa, pb = {t.setup: t for t in a.trades}, {t.setup: t for t in b.trades}
    out = []
    for sid in sorted(pa.keys() | pb.keys()):
        x, y = pa.get(sid), pb.get(sid)
        worst = min((t for t in (x, y) if t), key=lambda t: t.net)
        same = x and y and (x.model, x.outcome, x.entry) == (y.model, y.outcome, y.entry)
        worst.ambiguous = not same or worst.model == "C"
        out.append(worst)
    a.trades = sorted(out, key=lambda t: t.ts)
    return a


def _job(args) -> list[dict]:
    root, d, base, cfgs, costs = args
    day = load_day(root, d, base)
    return [asdict(run_day(Settings.model_validate(c), day, costs)) for c in cfgs]


def run_many(cfgs: list[Settings], days: list[date], root: str, costs: Costs,
             base: Path | None = None, workers: int | None = None, progress=None) \
        -> list[list[DayResult]]:
    """results[config][day]. Each day is independent, so days run in parallel."""
    dumps = [c.model_dump() for c in cfgs]
    jobs = [(root, d, base, dumps, costs) for d in days]
    per_day = []
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    if workers == 1:
        it = map(_job, jobs)
        for i, r in enumerate(it, 1):
            per_day.append(r)
            if progress:
                progress(i, len(jobs))
    else:
        with ProcessPoolExecutor(workers) as ex:
            for i, r in enumerate(ex.map(_job, jobs), 1):
                per_day.append(r)
                if progress:
                    progress(i, len(jobs))

    def back(d: dict) -> DayResult:
        return DayResult(**(d | {"trades": [Trade(**t) for t in d["trades"]]}))

    return [[back(day[i]) for day in per_day] for i in range(len(cfgs))]
