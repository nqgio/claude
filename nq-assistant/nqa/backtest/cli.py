"""Backtest and data-import commands."""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

from ..config import data_dir, load_settings


def add_parsers(sub) -> None:
    b = sub.add_parser("backtest", help="test the strategy on historical sessions")
    b.add_argument("--start", type=date.fromisoformat)
    b.add_argument("--end", type=date.fromisoformat)
    b.add_argument("--slippage", type=float, default=0.5, help="points per market fill")
    b.add_argument("--delay", type=float, default=3.0, help="seconds from alert to your fill")
    b.add_argument("--workers", type=int)
    b.add_argument("--quick", action="store_true", help="your settings only, no comparisons")
    b.add_argument("--synthetic", type=int, metavar="DAYS",
                   help="use invented sessions to check the software (not the strategy)")
    i = sub.add_parser("import-data", help="add historical data")
    i.add_argument("source", choices=["databento", "tradingview-csv", "recorded"])
    i.add_argument("file", nargs="?", type=Path, help="for tradingview-csv")
    i.add_argument("--start", type=date.fromisoformat, default=date.today() - timedelta(days=365))
    i.add_argument("--end", type=date.fromisoformat, default=date.today() - timedelta(days=1))
    i.add_argument("--yes", action="store_true", help="accept the quoted cost without asking")


def make_synthetic(root: str, n: int, base: Path) -> None:
    import gzip

    from ..contracts import raw_symbol
    from ..providers.simulation import history, session
    from ..tickfile import write_bars
    from ..timeutil import closed_reason
    from .data import root_dir
    folder, d, seed, by = root_dir(root, base), date(2026, 12, 30), 0, {}
    (folder / "ticks").mkdir(parents=True, exist_ok=True)
    while seed < n:
        if not closed_reason(d):
            hist = history(d, seed, 27700.0)
            kind = ("short", "long", "mixed", "choppy", "choppy")[seed % 5]
            with gzip.open(folder / "ticks" / f"{d}.csv.gz", "wt") as f:
                f.writelines(f"{t.ts:.6f},{t.price:.2f},{t.size}\n"
                             for t in session(d, kind, seed, hist))
            # Days overlap in the invented history, so the newer bar for a minute wins.
            bars = by.setdefault(raw_symbol(root, d), {})
            for b in hist:
                bars.setdefault(b.ts, b)
            seed += 1
        d -= timedelta(days=1)
    for sym, bars in by.items():
        write_bars(folder / "bars" / f"{sym}.csv", [bars[k] for k in sorted(bars)])


def main(a) -> int:
    cfg = load_settings()
    root = cfg.risk.instrument
    if a.cmd == "import-data":
        return _import(a, root)
    from .data import available
    from .report import build, save, to_text
    from .run import Costs
    base = None
    if a.synthetic:
        base = data_dir() / "synthetic"
        make_synthetic(root, a.synthetic, base)
    days = [(d, q) for d, q in available(root, base)
            if (not a.start or d >= a.start) and (not a.end or d <= a.end)]
    if not days:
        print("No historical sessions found. Add some first:  python -m nqa import-data databento")
        return 1

    def progress(i: int, n: int) -> None:
        print(f"\r  {i}/{n} sessions", end="", file=sys.stderr, flush=True)

    rep = build(cfg, days, root, Costs(a.slippage, a.delay), synthetic=bool(a.synthetic), base=base,
                workers=a.workers, progress=progress, quick=a.quick)
    print(file=sys.stderr)
    p = save(rep)
    sys.stdout.reconfigure(encoding="utf-8")
    print(to_text(rep))
    print(f"Saved to {p}")
    return 0


def _import(a, root: str) -> int:
    from . import data
    if a.source == "recorded":
        print(f"Added {data.import_recorded(root)} recorded sessions.")
    elif a.source == "tradingview-csv":
        if not a.file:
            print("Give the exported CSV file.")
            return 2
        print(f"{data.import_bars_csv(a.file, root):,} one-minute bars stored. Bars do not show the "
              "order of prices inside a minute, so results that depend on it are marked ambiguous.")
    else:
        from .. import secrets
        key = secrets.get("databento_api_key")
        if not key:
            print("Save your Databento API key in the app's Settings first.")
            return 1

        def confirm(text: str) -> bool:
            print(text)
            return a.yes or input("Download? [y/N] ").strip().lower() == "y"

        data.databento_download(key, root, a.start, a.end, confirm)
    return 0
