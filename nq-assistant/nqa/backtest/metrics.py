"""Performance statistics, and a deliberately sceptical reading of them."""
from __future__ import annotations

import random
from collections import defaultdict
from datetime import date

from .run import DayResult, Trade

MIN_TRADES = 30


def stats(trades: list[Trade]) -> dict:
    n = len(trades)
    if not n:
        return {"trades": 0}
    net, r = [t.net for t in trades], [t.r for t in trades]
    wins, losses = [x for x in net if x > 0], [x for x in net if x <= 0]
    eq = peak = dd = 0.0
    streak = worst = 0
    for x in net:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        streak = streak + 1 if x <= 0 else 0
        worst = max(worst, streak)
    gross = -sum(losses)
    lo, hi = interval(net)
    return {
        "trades": n, "win_rate": len(wins) / n, "net": sum(net), "expectancy": sum(net) / n,
        "expectancy_r": sum(r) / n, "ci_low": lo, "ci_high": hi,
        "profit_factor": sum(wins) / gross if gross else None,
        "avg_win": sum(wins) / len(wins) if wins else 0.0,
        "avg_loss": sum(losses) / len(losses) if losses else 0.0,
        "max_drawdown": dd, "max_losing_streak": worst,
        "avg_minutes": sum(t.minutes for t in trades) / n,
        "points_before_costs": sum(t.points for t in trades),
    }


def interval(x: list[float], reps: int = 2000) -> tuple[float, float]:
    """95% bootstrap range for the average result of a trade."""
    if len(x) < 2:
        return (float("-inf"), float("inf")) if not x else (x[0], x[0])
    rnd, n = random.Random(7), len(x)
    m = sorted(sum(rnd.choices(x, k=n)) / n for _ in range(reps))
    return m[int(reps * .025)], m[int(reps * .975)]


def verdict(s: dict) -> str:
    n = s["trades"]
    if n == 0:
        return "No trades"
    if n < MIN_TRADES:
        return f"Only {n} trades: too few to judge"
    if s["ci_low"] > 0:
        return "Positive after costs in this sample"
    if s["ci_high"] < 0:
        return "Losing after costs in this sample"
    return "Not distinguishable from break-even"


def group(trades: list[Trade], key) -> dict[str, dict]:
    g: dict[str, list[Trade]] = defaultdict(list)
    for t in trades:
        g[key(t)].append(t)
    out = {k: stats(g[k]) for k in sorted(g)}
    return {k: v | {"verdict": verdict(v)} for k, v in out.items()}


def quarter_hour(t: Trade) -> str:
    h, m = int(t.time[:2]), int(t.time[3:5])
    return f"{h:02}:{m // 15 * 15:02}"


def weekday(t: Trade) -> str:
    d = date.fromisoformat(t.date).weekday()
    return f"{d + 1} {('Mon', 'Tue', 'Wed', 'Thu', 'Fri')[d]}"


def summarise(days: list[DayResult], ambiguous: bool = False) -> dict:
    """Headline numbers use only trades whose intrabar order is known, unless told otherwise."""
    every = [t for d in days for t in d.trades]
    sure = [t for t in every if not t.ambiguous]
    s = stats(every if ambiguous else sure)
    amb = [t for t in every if t.ambiguous]
    return s | {
        "verdict": verdict(s), "days": len(days), "setups": sum(d.setups for d in days),
        "armed": sum(d.armed for d in days), "signals": sum(d.signals for d in days),
        "missed": sum(d.missed for d in days), "too_big": sum(d.too_big for d in days),
        "skipped": sum(d.skipped for d in days), "ambiguous": len(amb),
        "ambiguous_worst_net": sum(t.net for t in amb),
    }


def breakdowns(days: list[DayResult]) -> dict:
    t = [x for d in days for x in d.trades if not x.ambiguous]
    return {"Month": group(t, lambda x: x.date[:7]), "Direction": group(t, lambda x: x.direction),
            "Entry model": group(t, lambda x: x.model), "Time of day (ET)": group(t, quarter_hour),
            "Day of week": group(t, weekday), "Outcome": group(t, lambda x: x.outcome)}


def equity(days: list[DayResult]) -> list[list]:
    out, eq = [], 0.0
    for d in days:
        for t in d.trades:
            if not t.ambiguous:
                eq += t.net
                out.append([t.date, round(eq, 2)])
    return out
