"""High-impact economic events. When the calendar cannot be read the app says so; it never shows
"no news" for "unknown"."""
from __future__ import annotations

import json
import logging
from datetime import datetime

import httpx

from .config import NewsCfg, atomic_write, data_dir
from .timeutil import et, now_utc

log = logging.getLogger("nqa.news")
MIN_REFETCH_S = 1800


def parse(raw: list[dict], cfg: NewsCfg) -> list[dict]:
    out = []
    for e in raw:
        if e.get("country") not in cfg.currencies or e.get("impact") not in cfg.impacts:
            continue
        try:
            ts = datetime.fromisoformat(e["date"]).timestamp()
        except (KeyError, ValueError):
            continue
        out.append({"ts": ts, "title": str(e.get("title", ""))[:120], "impact": e["impact"],
                    "currency": e["country"], "forecast": str(e.get("forecast") or ""),
                    "previous": str(e.get("previous") or "")})
    return sorted(out, key=lambda e: e["ts"])


class Calendar:
    def __init__(self, cfg: NewsCfg) -> None:
        self.cfg, self.file = cfg, data_dir() / "calendar.json"
        self.raw: list[dict] | None = None
        self.fetched = 0.0
        self.error: str | None = None
        self.tried = 0.0
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            self.raw, self.fetched = d["events"], d["fetched"]
        except (OSError, ValueError, KeyError):
            pass

    async def refresh(self) -> None:
        now = now_utc()
        if not self.cfg.enabled or now - max(self.fetched, self.tried) < MIN_REFETCH_S:
            return
        self.tried = now
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:
                r = await c.get(self.cfg.url, headers={"User-Agent": "nq-assistant/1.0"})
                r.raise_for_status()
                raw = r.json()
            if not isinstance(raw, list):
                raise ValueError("unexpected calendar format")
            self.raw, self.fetched, self.error = raw, now, None
            atomic_write(self.file, json.dumps({"fetched": now, "events": raw}))
        except (httpx.HTTPError, ValueError) as e:
            self.error = f"{type(e).__name__}: {e}"[:200]
            log.warning("calendar fetch failed: %s", self.error)

    def _covers(self, now: float) -> bool:
        """The feed holds one calendar week (Sunday to Saturday)."""
        week = lambda t: (et(t).date().toordinal()) // 7  # noqa: E731  ordinal 0 mod 7 = Sunday
        return self.raw is not None and week(self.fetched) == week(now)

    def view(self, now: float) -> dict:
        if not self.cfg.enabled:
            return {"status": "off", "events": []}
        if not self._covers(now):
            return {"status": "unavailable", "error": self.error or "not loaded yet", "events": []}
        ev = [e for e in parse(self.raw, self.cfg) if e["ts"] >= now - 900]
        return {"status": "ok", "fetched": self.fetched, "events": ev[:12]}

    def due(self, before: float, now: float) -> list[tuple[dict, int]]:
        """(event, minutes) warnings that became due between two clock readings."""
        v = self.view(now)
        return [(e, m) for e in v["events"] for m in self.cfg.warn_minutes
                if before < e["ts"] - m * 60 <= now]
