"""Delivers notifications on every enabled channel at once. One failing channel never delays or
blocks another, and every result is recorded."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable

import httpx

from .. import secrets
from ..config import NotifyCfg
from . import desktop, sounds

log = logging.getLogger("nqa.notify")
COLORS = {"developing": 0xE0B341, "armed": 0x4C8DFF, "entry": 0x2FBF71, "invalidated": 0xE5484D,
          "rr_wait": 0x8B93A7}
WEB_DEADLINE_S = 8.0


class Dispatcher:
    def __init__(self, cfg: Callable[[], NotifyCfg], url: str) -> None:
        self.cfg, self.url = cfg, url
        self.http = httpx.AsyncClient(timeout=5)
        self.tasks: set[asyncio.Task] = set()
        self.last_errors: dict[str, str] = {}

    async def close(self) -> None:
        if self.tasks:
            await asyncio.wait(self.tasks, timeout=5)
        await self.http.aclose()

    def send(self, stage: str, title: str, body: str, *, remote: bool = True,
             received: float | None = None,
             done: Callable[[dict, float], None] | None = None) -> None:
        """Fire and forget. `received` is time.perf_counter() when the causing data arrived."""
        t = asyncio.get_running_loop().create_task(
            self._send(stage, title, body, remote, received or time.perf_counter(), done))
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def _send(self, stage, title, body, remote, received, done) -> None:
        c = self.cfg()
        jobs: dict[str, Awaitable] = {}
        if c.sound:
            jobs["sound"] = asyncio.to_thread(sounds.play, stage)
        if c.desktop:
            jobs["desktop"] = asyncio.to_thread(desktop.show, title, body, self.url,
                                                stage in ("entry", "error"))
        if remote and c.discord:
            jobs["discord"] = self._discord(stage, title, body)
        if remote and c.phone:
            jobs["phone"] = self._ntfy(stage, title, body)
        started = (time.perf_counter() - received) * 1000
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
        out = {}
        for name, r in zip(jobs, results):
            if isinstance(r, BaseException):
                out[name] = f"failed: {type(r).__name__}: {self._scrub(str(r))}"[:200]
                self.last_errors[name] = out[name]
                log.warning("%s notification %s", name, out[name])
            else:
                out[name] = "ok"
                self.last_errors.pop(name, None)
        if done:
            done(out, started)

    @staticmethod
    def _scrub(text: str) -> str:
        for name in ("discord_webhook", "ntfy_topic"):
            if v := secrets.get(name):
                text = text.replace(v, "[hidden]")
        return text

    async def _post(self, url: str, **kw) -> None:
        """Retry briefly on rate limits and server errors, then give up: old alerts are useless."""
        end = time.monotonic() + WEB_DEADLINE_S
        while True:
            wait = 0.5
            try:
                r = await self.http.post(url, **kw)
                if r.status_code < 400:
                    return
                if r.status_code != 429 and r.status_code < 500:
                    raise RuntimeError(f"HTTP {r.status_code}")
                wait = float(r.headers.get("retry-after", wait))
                err = f"HTTP {r.status_code}"
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                err = type(e).__name__      # anything later may have been delivered: no retry
            if time.monotonic() + wait > end:
                raise RuntimeError(err)
            await asyncio.sleep(wait)

    async def _discord(self, stage: str, title: str, body: str) -> None:
        hook = secrets.get("discord_webhook")
        if not hook:
            raise RuntimeError("no Discord webhook saved")
        await self._post(hook, json={
            "username": "NQ Assistant", "allowed_mentions": {"parse": []},
            "embeds": [{"title": title, "description": body, "color": COLORS.get(stage, 0x8B93A7)}]})

    async def _ntfy(self, stage: str, title: str, body: str) -> None:
        topic = secrets.get("ntfy_topic")
        if not topic:
            raise RuntimeError("no ntfy topic saved")
        await self._post(self.cfg().ntfy_server, json={
            "topic": topic, "title": title, "message": body,
            "priority": 5 if stage in ("entry", "error") else 3,
            "tags": {"entry": ["rotating_light"], "armed": ["bell"], "invalidated": ["x"]}.get(
                stage, ["chart_with_upwards_trend"])})
