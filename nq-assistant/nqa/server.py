"""Local web server: REST, WebSocket and the dashboard. Reachable from this computer only."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Body, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from . import __version__, secrets
from .ai import PRICES
from .config import Settings, data_dir
from .runtime import Runtime
from .store import Store, journal_rows, to_csv, to_xlsx, trade_rows
from .timeutil import et, now_utc, trade_date

log = logging.getLogger("nqa.server")
WEB = Path(__file__).parent / "web"
PUSH_S = 0.2


class TradeIn(BaseModel):
    setup_id: str | None = None
    direction: Literal["short", "long"]
    contracts: int = Field(ge=1, le=1000)
    entry: float = Field(gt=0)
    stop: float | None = Field(None, gt=0)
    target: float | None = Field(None, gt=0)
    entry_ts: float | None = None
    notes: str = Field("", max_length=4000)


class TradeUpdate(BaseModel):
    exit: float | None = Field(None, gt=0)
    exit_ts: float | None = None
    entry: float | None = Field(None, gt=0)
    contracts: int | None = Field(None, ge=1, le=1000)
    commission: float | None = Field(None, ge=0)
    notes: str | None = Field(None, max_length=4000)


def create_app(cfg: Settings, store: Store | None = None) -> FastAPI:
    store = store or Store(data_dir() / "journal.db")

    @asynccontextmanager
    async def life(app: FastAPI):
        app.state.rt = rt = Runtime(cfg, store)
        rt.on_fatal = getattr(app.state, "on_fatal", lambda: None)
        rt.start()
        yield
        await rt.stop()

    app = FastAPI(title="NQ Assistant", version=__version__, lifespan=life, docs_url=None,
                  redoc_url=None, openapi_url=None)
    hosts = {f"{h}:{cfg.server.port}" for h in ("127.0.0.1", "localhost")}

    def trusted(headers) -> bool:
        """Only pages served by this app may talk to it, so other websites cannot."""
        origin = headers.get("origin")
        return headers.get("host") in hosts and \
            (origin is None or origin.removeprefix("http://") in hosts)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not trusted(request.headers):
            return JSONResponse({"detail": "Forbidden"}, 403)
        r = await call_next(request)
        r.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else "no-cache"
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; " \
            "style-src 'self' 'unsafe-inline'; connect-src 'self' ws://127.0.0.1:* ws://localhost:*"
        return r

    rt = lambda: app.state.rt  # noqa: E731

    # ---- live stream
    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        if not trusted(sock.headers):
            await sock.close(4403)
            return
        await sock.accept()
        epoch = sent = -1
        last_n = -1
        try:
            while True:
                r = rt()
                v, bars = r.view(), r.engine.bars
                if v["epoch"] != epoch:
                    epoch, sent = v["epoch"], len(bars)
                    v["bars"] = [b.to_list() for b in bars[-1500:]]
                elif len(bars) != sent:
                    # The day roll trims old bars; then the count shrinks and only new ones matter.
                    v["new_bars"] = [b.to_list() for b in bars[max(0, sent - 1):]] \
                        if len(bars) > sent else [b.to_list() for b in bars[-2:]]
                    sent = len(bars)
                notes = store.notifications(60)
                key = hash(tuple((x["n"], str(x["channels"])) for x in notes))
                if key != last_n:
                    v["notifications"], last_n = notes, key
                await sock.send_json(v)
                await asyncio.sleep(PUSH_S)
        except (WebSocketDisconnect, RuntimeError):
            pass

    @app.get("/api/health")
    async def health():
        r = rt()
        return {"ok": r.fatal is None, "pid": os.getpid(), "version": __version__,
                "state": r.state, "phase": r.phase()["name"], "wanted": r._wanted(),
                "now": now_utc()}

    @app.get("/api/view")
    async def view():
        return rt().view()

    # ---- settings and secrets
    @app.get("/api/settings")
    async def get_settings():
        replays = [p.name for p in sorted((data_dir() / "ticks").glob("*.csv*"), reverse=True)] \
            if (data_dir() / "ticks").exists() else []
        return {"settings": rt().cfg.model_dump(), "secrets": secrets.status(),
                "schema": Settings.model_json_schema(), "replays": replays, "ai_prices": PRICES,
                "data_dir": str(data_dir())}

    @app.put("/api/settings")
    async def put_settings(body: dict = Body()):
        try:
            new = Settings.model_validate(body)
        except ValidationError as e:
            raise HTTPException(422, [{"field": ".".join(map(str, x["loc"])), "msg": x["msg"]}
                                      for x in e.errors()])
        port = new.server.port != rt().cfg.server.port
        return {"restarted_feed": rt().apply_settings(new), "needs_app_restart": port}

    @app.put("/api/secrets/{name}")
    async def put_secret(name: str, value: str = Body(embed=True, max_length=2000)):
        value = value.strip()
        if name not in secrets.NAMES:
            raise HTTPException(404)
        if name == "discord_webhook" and value and not value.startswith(
                ("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")):
            raise HTTPException(422, "That is not a Discord webhook URL")
        try:
            await asyncio.to_thread(secrets.put, name, value)
        except Exception as e:  # keyring backends raise their own types
            raise HTTPException(500, f"Could not reach the credential store: {type(e).__name__}")
        return secrets.status()

    # ---- controls
    @app.post("/api/bias")
    async def bias(value: Literal["Bullish", "Bearish", "Neutral"] | None = Body(None, embed=True)):
        rt().set_bias(value)
        return {"bias": rt().engine.bias}

    @app.post("/api/connect")
    async def connect():
        rt().connect_now()
        return {"ok": True}

    @app.post("/api/simulate-outage")
    async def outage(seconds: float = Body(8, embed=True, ge=1, le=120)):
        r = rt()
        if not r.simulated or r.provider is None:
            raise HTTPException(409, "Only available in simulation or replay")
        return {"ok": r.provider.pause(seconds)}

    @app.post("/api/test-notification")
    async def test_notification(stage: Literal["developing", "armed", "entry", "invalidated"] =
                                Body("entry", embed=True)):
        fut = asyncio.get_running_loop().create_future()
        rt().notifier.send(stage, f"TEST | {stage.upper()} notification",
                           "This is a test. No market signal.\nNothing to do.",
                           done=lambda ch, ms: fut.set_result({"channels": ch, "ms": round(ms, 1)}))
        return await fut

    # ---- journal
    @app.get("/api/setups")
    async def setups(kind: Literal["LIVE", "SIM", "REPLAY"] = "LIVE"):
        return store.setups(kind)

    @app.get("/api/setups/{run}/{sid}/chart.svg")
    async def setup_chart(run: str, sid: str):
        if not (s := rt().snapshot_svg(run, sid)):
            raise HTTPException(404)
        return Response(s, media_type="image/svg+xml")

    @app.post("/api/setups/{run}/{sid}/analyse")
    async def analyse(run: str, sid: str):
        r = rt()
        if not r.cfg.ai.enabled:
            raise HTTPException(409, "AI review is switched off in Settings")
        live = next((x for x in r.engine.history if x.id == sid), None)
        if run != r.run_id or live is None:
            raise HTTPException(409, "Only setups from the current session can be reviewed")
        r.ask_ai(r.engine.snapshot(live))
        return {"ok": True}

    @app.get("/api/trades")
    async def trades(kind: Literal["LIVE", "SIM", "REPLAY"] = "LIVE"):
        return store.trades(kind)

    @app.post("/api/trades")
    async def add_trade(t: TradeIn):
        r = rt()
        ts = t.entry_ts or r.now()
        inst, risk = r.cfg.risk.instrument, r.cfg.risk
        n = store.add_trade(r.run_id, t.model_dump() | {
            "entry_ts": ts, "date": str(trade_date(ts)), "instrument": inst,
            "accounts": risk.accounts, "commission": 2 * risk.commission_per_side * t.contracts})
        r.refresh_day()
        return {"n": n}

    @app.patch("/api/trades/{n}")
    async def update_trade(n: int, t: TradeUpdate):
        d = t.model_dump(exclude_unset=True)
        if d.get("exit") is not None:
            d.setdefault("exit_ts", rt().now())
        if not store.update_trade(n, d):
            raise HTTPException(404)
        rt().refresh_day()
        return {"ok": True}

    @app.delete("/api/trades/{n}")
    async def delete_trade(n: int):
        if not store.delete_trade(n):
            raise HTTPException(404)
        rt().refresh_day()
        return {"ok": True}

    @app.get("/api/sessions")
    async def sessions(kind: Literal["LIVE", "SIM", "REPLAY"] = "LIVE"):
        return store.sessions(kind)

    @app.get("/api/export.{fmt}")
    async def export(fmt: Literal["csv", "xlsx"], what: Literal["setups", "trades"] = "setups",
                     kind: Literal["LIVE", "SIM", "REPLAY"] = "LIVE"):
        s, t = journal_rows(store.setups(kind, 100_000)), trade_rows(store.trades(kind, 100_000))
        name = f"nq-assistant-{kind.lower()}-{et(now_utc()).date()}"
        if fmt == "csv":
            body, mime = to_csv(s if what == "setups" else t).encode("utf-8-sig"), "text/csv"
            name += f"-{what}"
        else:
            body = to_xlsx({"Detected setups": s, "Trades I confirmed": t})
            mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return Response(body, media_type=mime,
                        headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"'})

    @app.get("/api/backtests")
    async def backtests():
        import json
        out = []
        for p in sorted((data_dir() / "backtests").glob("*.json"), reverse=True)[:20]:
            try:
                out.append({"name": p.stem} | json.loads(p.read_text(encoding="utf-8")))
            except ValueError:
                continue
        return out

    # ---- dashboard
    if (WEB / "assets").exists():
        app.mount("/assets", StaticFiles(directory=WEB / "assets"))

    @app.get("/{path:path}")
    async def page(path: str):
        if path.startswith("api"):
            raise HTTPException(404)
        f = (WEB / path).resolve()
        if path and f.is_file() and WEB.resolve() in f.parents:
            return FileResponse(f)
        if not (WEB / "index.html").exists():
            raise HTTPException(503, "Dashboard files are missing")
        return FileResponse(WEB / "index.html")

    return app
