"""Comparisons and walk-forward validation. Every variant is reported, including the bad ones."""
from __future__ import annotations

import itertools
import json
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from ..config import Settings, atomic_write, data_dir
from .metrics import breakdowns, equity, stats, summarise, verdict
from .run import Costs, DayResult, run_many

Override = dict[str, dict]


def _models(on: str) -> Override:
    return {"strategy": {f"model_{m}": m in on for m in "abc"}}


# One change at a time around your own settings. Your settings are always the first row.
VARIANTS: list[tuple[str, str, Override]] = [
    ("Entry model", "Model A only", _models("a")),
    ("Entry model", "Model B only", _models("b")),
    ("Entry model", "Model C only", _models("c")),
    ("Displacement", "Low sensitivity (3.0x ATR)", {"strategy": {"displacement_sensitivity": "low"}}),
    ("Displacement", "Normal (2.0x ATR)", {"strategy": {"displacement_sensitivity": "normal"}}),
    ("Displacement", "High sensitivity (1.5x ATR)", {"strategy": {"displacement_sensitivity": "high"}}),
    ("Entry depth", "0.5", {"strategy": {"entry_fib": 0.5}}),
    ("Entry depth", "0.6025", {"strategy": {"entry_fib": 0.6025}}),
    ("Entry depth", "0.70", {"strategy": {"entry_fib": 0.70}}),
    ("Stop", "Beyond the sweep", {"risk": {"stop_mode": "sweep"}}),
    ("Stop", "Beyond the pullback structure", {"risk": {"stop_mode": "structure"}}),
    ("Minimum reward-to-risk", "1:1", {"risk": {"min_rr": 1.0}}),
    ("Minimum reward-to-risk", "1:1.5", {"risk": {"min_rr": 1.5}}),
    ("Minimum reward-to-risk", "1:2", {"risk": {"min_rr": 2.0}}),
    ("Target", "Displacement extreme (TP1)", {"risk": {"rr_target": "tp1"}}),
    ("Target", "Opposing liquidity (TP2)", {"risk": {"rr_target": "tp2"}}),
    ("Retest wait", "3 candles", {"strategy": {"retest_max_bars": 3}}),
    ("Retest wait", "5 candles", {"strategy": {"retest_max_bars": 5}}),
    ("Retest wait", "8 candles", {"strategy": {"retest_max_bars": 8}}),
    ("Bias filter", "Off", {"strategy": {"bias_filter": "off"}}),
    ("Bias filter", "Strict", {"strategy": {"bias_filter": "strict"}}),
    ("Window", "09:30-10:00", {"session": {"signal_end": "10:00"}}),
    ("Window", "09:30-10:30", {"session": {"signal_end": "10:30"}}),
    ("Window", "10:00-11:00", {"session": {"signal_start": "10:00"}}),
]
GRID = {("strategy", "displacement_sensitivity"): ["low", "normal", "high"],
        ("strategy", "entry_fib"): [0.5, 0.6025], ("risk", "min_rr"): [1.0, 1.5, 2.0]}


def override(cfg: Settings, o: Override) -> Settings:
    d = cfg.model_dump()
    for sec, kv in o.items():
        d[sec] |= kv
    return Settings.model_validate(d)


def grid() -> list[Override]:
    out = []
    for combo in itertools.product(*GRID.values()):
        o: Override = {}
        for (sec, k), v in zip(GRID, combo):
            o.setdefault(sec, {})[k] = v
        out.append(o)
    return out


def walk_forward(names: list[str], results: list[list[DayResult]], base: list[DayResult],
                 folds: int = 5, min_train: int = 20) -> dict:
    """Pick settings on the past only, score them on the next unseen block, roll forward."""
    n = len(base)
    size = n // (folds + 1)
    if size < 5:
        return {"error": f"{n} sessions are too few for walk-forward testing (need "
                         f"{5 * (folds + 1)})"}
    rows, picked, plain = [], [], []
    for f in range(1, folds + 1):
        a, b = size * f, size * (f + 1) if f < folds else n
        best, score = None, float("-inf")
        for i, res in enumerate(results):
            s = stats([t for d in res[:a] for t in d.trades if not t.ambiguous])
            if s["trades"] >= min_train and s["expectancy_r"] > score:
                best, score = i, s["expectancy_r"]
        test = (results[best] if best is not None else base)[a:b]
        own = base[a:b]
        picked += test
        plain += own
        ts, os_ = summarise(test), summarise(own)
        rows.append({"train_end": base[a - 1].date, "test_from": base[a].date,
                     "test_to": base[b - 1].date,
                     "chosen": names[best] if best is not None else "your settings (too few trades)",
                     "train_expectancy_r": score if best is not None else None,
                     "test_trades": ts["trades"], "test_expectancy_r": ts.get("expectancy_r"),
                     "yours_expectancy_r": os_.get("expectancy_r")})
    return {"folds": rows, "tuned_out_of_sample": summarise(picked),
            "yours_same_period": summarise(plain)}


def build(cfg: Settings, days: list[tuple[date, str]], root: str, costs: Costs, *, label: str = "",
          synthetic: bool = False, base: Path | None = None, workers: int | None = None,
          progress=None, quick: bool = False) -> dict:
    cfg = override(cfg, {"data": {"provider": "replay"}})
    variants, g = ([], []) if quick else (VARIANTS, grid())
    cfgs = [cfg, *(override(cfg, o) for _, _, o in variants), *(override(cfg, o) for o in g)]
    res = run_many(cfgs, [d for d, _ in days], root, costs, base, workers, progress)
    mine, var, gr = res[0], res[1:1 + len(variants)], res[1 + len(variants):]
    cut = int(len(mine) * 0.7)
    names = [", ".join(f"{k}={v}" for kv in o.values() for k, v in kv.items()) for o in g]
    q = [x for _, x in days]
    return {
        "created": datetime.now().isoformat(timespec="seconds"), "label": label,
        "synthetic": synthetic, "instrument": root, "from": str(days[0][0]), "to": str(days[-1][0]),
        "sessions": len(days), "tick_sessions": q.count("ticks"), "bar_sessions": q.count("bars"),
        "costs": asdict(costs) | {"commission_per_side": cfg.risk.commission_per_side},
        "settings": {"strategy": cfg.strategy.model_dump(), "risk": cfg.risk.model_dump()},
        "overall": summarise(mine), "in_sample": summarise(mine[:cut]),
        "out_of_sample": summarise(mine[cut:]) | {"from": mine[cut].date if cut < len(mine) else ""},
        "breakdowns": breakdowns(mine), "equity": equity(mine),
        "variants": [{"group": gname, "name": name} | summarise(r)
                     for (gname, name, _), r in zip(variants, var)],
        "walk_forward": {"error": "Skipped in a quick run"} if quick else
        walk_forward(names, gr, mine),
        "trades": [asdict(t) for d in mine for t in d.trades],
    }


def save(rep: dict) -> Path:
    folder = data_dir() / "backtests"
    folder.mkdir(exist_ok=True)
    p = folder / f"{rep['created'].replace(':', '')}{'-synthetic' if rep['synthetic'] else ''}.json"
    atomic_write(p, json.dumps(rep))
    atomic_write(p.with_suffix(".md"), to_text(rep))
    return p


def _row(name: str, s: dict) -> str:
    if not s["trades"]:
        return f"| {name} | 0 | | | | | | {s.get('verdict', 'No trades')} |"
    pf = f"{s['profit_factor']:.2f}" if s["profit_factor"] is not None else "n/a"
    return (f"| {name} | {s['trades']} | {s['win_rate']:.0%} | {pf} | {s['expectancy_r']:+.2f}R | "
            f"${s['expectancy']:+,.2f} | ${s['max_drawdown']:,.0f} | {s.get('verdict') or verdict(s)} |")


def to_text(r: dict) -> str:
    head = ["| | Trades | Win rate | Profit factor | Avg R | Avg $ | Max drawdown | Reading |",
            "|---|---|---|---|---|---|---|---|"]
    o = r["overall"]
    warn = "> **SYNTHETIC DATA.** Prices were invented to test the software. These results say " \
           "nothing about whether the strategy makes money.\n\n" if r["synthetic"] else ""
    out = [f"# Backtest {r['instrument']} {r['from']} to {r['to']}\n", warn +
           f"{r['sessions']} sessions: {r['tick_sessions']} with real tick order, "
           f"{r['bar_sessions']} with 1-minute bars only. Per contract, after "
           f"${r['costs']['commission_per_side']:.2f} commission per side, "
           f"{r['costs']['slip_points']} points slippage per market fill and a "
           f"{r['costs']['delay_s']:g} s manual reaction delay.\n",
           "## Your settings\n", *head, _row("All sessions", o), _row("First 70%", r["in_sample"]),
           _row(f"Last 30% (from {r['out_of_sample']['from']})", r["out_of_sample"]),
           f"\nFunnel: {o['setups']} setups, {o['armed']} armed, {o['signals']} entry signals, "
           f"{o['trades'] + o['ambiguous']} trades. Not traded: {o['missed']} ran away before a "
           f"manual fill, {o['skipped']} while already in a trade or past the daily limit, "
           f"{o['too_big']} over the risk limit. {o['ambiguous']} trades are ambiguous because the "
           f"order inside a bar is unknown; they are left out above and would add "
           f"${o['ambiguous_worst_net']:+,.0f} at worst.\n"]
    for name, g in r["breakdowns"].items():
        out += [f"\n### By {name.lower()}\n", *head, *(_row(k, s) for k, s in g.items())]
    if r["variants"]:
        out += ["\n## One change at a time\n", "Compared on the same sessions. With this many "
            "comparisons some will look good by luck, so do not adopt the best row on that basis.\n",
            *head, _row("**Your settings**", o),
            *(_row(f"{v['group']}: {v['name']}", v) for v in r["variants"])]
    w = r["walk_forward"]
    out.append("\n## Walk-forward\n")
    if "error" in w:
        out.append(w["error"] + ".")
    else:
        out += ["Settings were picked on past sessions only, then scored on the next unseen block.\n",
                *head, _row("Tuned, out of sample", w["tuned_out_of_sample"]),
                _row("Your settings, same period", w["yours_same_period"]), "",
                "| Trained to | Tested | Chosen | Test trades | Test avg R | Yours avg R |",
                "|---|---|---|---|---|---|"]
        fr = lambda x: "" if x is None else f"{x:+.2f}"  # noqa: E731
        out += [f"| {f['train_end']} | {f['test_from']} to {f['test_to']} | {f['chosen']} | "
                f"{f['test_trades']} | {fr(f['test_expectancy_r'])} | {fr(f['yours_expectancy_r'])} |"
                for f in w["folds"]]
    return "\n".join(out) + "\n"
