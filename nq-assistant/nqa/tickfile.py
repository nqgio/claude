"""Trades on disk: `<date>_<root>.csv[.gz]` with `epoch_seconds,price,size` per line, plus
1-minute bars. The app records what it receives, which also builds your own backtest history."""
from __future__ import annotations

import gzip
import io
from datetime import date
from pathlib import Path
from typing import Iterator

from .bars import Bar, Tick


def _open(p: Path):
    return io.TextIOWrapper(gzip.open(p, "rb")) if p.suffix == ".gz" else p.open(encoding="utf-8")


def read_ticks(p: Path) -> Iterator[Tick]:
    with _open(p) as f:
        for line in f:
            a = line.rstrip("\n").split(",")
            try:
                yield Tick(float(a[0]), float(a[1]), max(1, int(float(a[2]))) if len(a) > 2 else 1)
            except (ValueError, IndexError):
                continue        # header, or a line cut short by a crash


def read_bars(p: Path) -> list[Bar]:
    out = []
    with _open(p) as f:
        for line in f:
            a = line.split(",")
            try:
                out.append(Bar(int(float(a[0])), *map(float, a[1:5]), int(float(a[5]))))
            except (ValueError, IndexError):
                continue
    return out


def write_bars(p: Path, bars: list[Bar]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(f"{b.ts},{b.o},{b.h},{b.l},{b.c},{b.v}\n" for b in bars), encoding="utf-8")


class TickRecorder:
    """Append-only, flushed about once a second so a crash loses almost nothing."""

    def __init__(self, folder: Path, root: str) -> None:
        self.folder, self.root = folder, root
        self.f, self.day, self._last_flush = None, None, 0.0
        folder.mkdir(parents=True, exist_ok=True)

    def path(self, d: date) -> Path:
        return self.folder / f"{d}_{self.root}.csv"

    def write(self, d: date, ticks: list[Tick], now: float) -> None:
        if d != self.day:
            self.close()
            self.f, self.day = self.path(d).open("a", encoding="utf-8"), d
        self.f.write("".join(f"{t.ts:.6f},{t.price:g},{t.size}\n" if t.price < 1e5
                             else f"{t.ts:.6f},{t.price:.2f},{t.size}\n" for t in ticks))
        if now - self._last_flush >= 1:
            self.f.flush()
            self._last_flush = now

    def flush(self) -> None:
        if self.f:
            self.f.flush()

    def close(self) -> None:
        if self.f:
            self.f.close()
        self.f = self.day = None

    def compress_old(self, today: date) -> None:
        for p in self.folder.glob("*.csv"):
            if p.name[:10] < str(today):
                with p.open("rb") as src, gzip.open(p.with_suffix(".csv.gz"), "wb") as dst:
                    while chunk := src.read(1 << 20):
                        dst.write(chunk)
                p.unlink()
