"""Ties feed, engine, journal and notifications together, and decides whether a signal may be sent."""
from __future__ import annotations

import asyncio
import json
import logging
import statistics
import time
from collections import deque
from datetime import date, datetime

from . import __version__, chart
from .ai import Analyst, build_input
from .bars import Bar, Tick
from .config import Settings, atomic_write, data_dir, save_settings
from .contracts import SPECS, display_symbol, raw_symbol
from .engine import Engine, Event
from .news import Calendar
from .notify import messages
from .notify.dispatcher import Dispatcher
from .providers import Provider, make_provider
from .providers.base import ProviderError
from .risk import DayState
from .store import Store
from .tickfile import TickRecorder, read_bars, read_ticks, write_bars
from .timeutil import closed_reason, et, et_ts, fmt_et, next_session_date, now_utc, trade_date

log = logging.getLogger("nqa.runtime")
CHUNK = 2000
QUIET_PREMARKET_S = 60
SETTLE_S = 300              # stay connected this long after the last simulated exit time


class Runtime:
    def __init__(self, cfg: Settings, store: Store) -> None:
        self.cfg, self.store = cfg, store
        self.notifier = Dispatcher(lambda: self.cfg.notify, f"http://127.0.0.1:{cfg.server.port}/")
        self.calendar = Calendar(cfg.news)
        self.analyst = Analyst(cfg.ai)
        self.provider: Provider | None = None
        self.recorder: TickRecorder | None = None
        self.epoch = 0                      # changes when the chart must be redrawn from scratch
        self.queue: deque[tuple[list[Tick], float]] = deque()
        self.wake = asyncio.Event()
        self.tasks: list[asyncio.Task] = []
        self.side: set[asyncio.Task] = set()
        self.forced = False                 # user pressed Connect outside session hours
        self.fatal: BaseException | None = None
        self.on_fatal = lambda: None
        self._restart = asyncio.Event()
        self._last_clock = 0.0
        self._received = 0.0
        self._down_since: float | None = None
        self._down_alerted = False
        self._reset()

    # ================================================================== lifecycle
    def _reset(self) -> None:
        self.engine = Engine(self.cfg, self._on_event, lambda: self._day_state)
        self._day_state = DayState()
        self.run_id = "LIVE"
        self.epoch += 1
        self.queue.clear()
        self.state, self.detail = "off", ""
        self.connected = False
        self.ever_live = False
        self.last_tick_ts = 0.0
        self.last_seen = 0.0                # clock time of the last trade received
        self.last_beat = 0.0
        self.lat: deque[float] = deque(maxlen=200)
        self.ticks_seen = 0
        self.incident: str | None = None
        self.incident_told = False
        self.incidents = 0
        self.bad_seconds = 0.0
        self.summary: dict | None = None
        self.summary_final = False
        self.busy_with_recovery = False

    def start(self) -> None:
        for coro in (self._feed_loop(), self._pump(), self._clock_loop()):
            t = asyncio.create_task(coro)
            t.add_done_callback(self._task_done)
            self.tasks.append(t)

    def _task_done(self, t: asyncio.Task) -> None:
        if t.cancelled() or not t.exception():
            return
        self.fatal = t.exception()
        log.critical("core task failed", exc_info=self.fatal)
        self.on_fatal()

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, *self.side, return_exceptions=True)
        if self.recorder:
            self.recorder.close()
        await self.notifier.close()

    def restart_feed(self) -> None:
        self._restart.set()

    def connect_now(self) -> None:
        self.forced = True
        self.restart_feed()

    # ================================================================== time
    def now(self) -> float:
        p = self.provider
        return (p.clock() if p else None) or now_utc()

    @property
    def simulated(self) -> bool:
        return self.cfg.data.provider in ("simulation", "replay")

    def _wanted(self) -> bool:
        """Should a live feed be connected right now?"""
        if self.simulated or self.forced:
            return True
        now = now_utc()
        d, s = et(now).date(), self.cfg.session
        return closed_reason(d, s.extra_closed_dates) is None and \
            et_ts(d, s.app_start) <= now < et_ts(d, s.sim_exit_time) + SETTLE_S

    def phase(self) -> dict:
        s, now = self.cfg.session, self.now()
        d = et(now).date()
        why = closed_reason(d, s.extra_closed_dates)
        if why is None:
            for name, start, end in (("waiting", "00:00", s.app_start),
                                     ("premarket", s.app_start, s.signal_start),
                                     ("session", s.signal_start, s.signal_end)):
                if now < et_ts(d, end):
                    return {"name": name, "ends": et_ts(d, end), "why": None}
        n = next_session_date(date.fromordinal(d.toordinal() + 1), s.extra_closed_dates)
        return {"name": "closed" if why else "after", "ends": et_ts(n, s.app_start), "why": why}

    # ================================================================== feed
    async def _feed_loop(self) -> None:
        backoff = 1.0
        while True:
            self._restart.clear()
            if not self._wanted():
                # Today's chart and summary stay visible; the next session starts from scratch.
                self.provider, self.connected = None, False
                self.state, self.detail = "off", "Outside session hours"
                if self.summary and not self.summary_final:
                    self._finish_session(final=True)
                await self._sleep(5)
                continue
            fresh = not self.simulated and self.engine.td not in (None, trade_date(now_utc()))
            if self.provider is None or fresh or self.state in ("off", "finished"):
                try:
                    await self._begin()
                    backoff = 1.0
                except ProviderError as e:      # only replay files fail here; wait for a change
                    self._problem("error", str(e))
                    await self._restart.wait()
                    continue
            self.state = "connecting"
            run = asyncio.create_task(self.provider.run(self, self.last_tick_ts or None))
            again = asyncio.create_task(self._restart.wait())
            try:
                await asyncio.wait({run, again}, return_when=asyncio.FIRST_COMPLETED)
                if again.done():
                    run.cancel()
                    await asyncio.gather(run, return_exceptions=True)
                    self.provider = None
                    continue
                run.result()
                if self.simulated:
                    while self.queue:
                        await asyncio.sleep(0.01)
                    self.connected, self.state, self.detail = False, "finished", "Finished"
                    self._finish_session()
                    await self._restart.wait()
                    self.provider = None
                    continue
                self._problem("disconnected", "The feed ended")
            except ProviderError as e:
                self._problem("error", str(e))
                backoff = 30.0
            except Exception as e:          # whatever a feed throws, reconnect
                if not isinstance(e, (OSError, asyncio.TimeoutError)):
                    log.exception("feed failed")
                self._problem("disconnected", str(e) or type(e).__name__)
            finally:
                again.cancel()
                if not run.done():
                    run.cancel()
                    await asyncio.gather(run, return_exceptions=True)
            self.connected = False
            await self._sleep(backoff)
            backoff = min(15.0, backoff * 2) if backoff < 30 else 1.0

    async def _sleep(self, s: float) -> None:
        try:
            await asyncio.wait_for(self._restart.wait(), s)
        except asyncio.TimeoutError:
            pass

    async def _begin(self) -> None:
        """New day, first start, or restart after a crash or settings change."""
        self._reset()
        if self.recorder:
            self.recorder.close()
        root, today = self.cfg.risk.instrument, trade_date(now_utc())
        self.provider = None
        self.provider = make_provider(self.cfg, self.cfg.data.symbol_override or raw_symbol(root, today))
        if self.simulated:
            self.run_id = f"{self.provider.run_kind}-{datetime.now():%Y%m%d-%H%M%S}"
            self.refresh_day()
            return
        self.refresh_day()
        self.recorder = TickRecorder(data_dir() / "ticks", root)
        await asyncio.to_thread(self.recorder.compress_old, today)
        bars, ticks = data_dir() / "bars" / f"{today}_{root}.csv", self.recorder.path(today)
        if bars.exists() and ticks.exists() and ticks.stat().st_size:
            # Same day: rebuild the exact state from what was recorded, silently.
            self.busy_with_recovery = True
            log.info("recovering today's session from disk")
            self.engine.warmup(read_bars(bars))
            changes = self._bias_changes()
            for i, t in enumerate(read_ticks(ticks)):
                while changes and changes[0][0] <= t.ts:
                    self.engine.set_manual_bias(changes.pop(0)[1])
                self.engine.on_tick(t)
                self.last_tick_ts = t.ts
                if i % CHUNK == 0:
                    await asyncio.sleep(0)
            for _, b in changes:
                self.engine.set_manual_bias(b)
            self.busy_with_recovery = False

    # ---- Sink interface, called by providers
    def on_history(self, bars: list[Bar]) -> None:
        self.engine.warmup(bars)
        self.epoch += 1
        if not self.simulated and bars:
            d = trade_date(now_utc())
            write_bars(data_dir() / "bars" / f"{d}_{self.cfg.risk.instrument}.csv", bars)

    def on_ticks(self, ticks: list[Tick]) -> None:
        self.queue.append((ticks, time.perf_counter()))
        self.wake.set()

    def on_connected(self, detail: str) -> None:
        self.connected, self.detail = True, detail
        self.last_beat = self.last_seen = self.now()
        self.state = "catching up"
        log.info("connected: %s", detail)

    def on_heartbeat(self) -> None:
        self.last_beat = self.now()

    def on_gap(self, detail: str) -> None:
        log.warning("gap: %s", detail)
        self.engine.data_gap(self.now())

    # ================================================================== trades in
    async def _pump(self) -> None:
        while True:
            await self.wake.wait()
            self.wake.clear()
            while self.queue:
                ticks, received = self.queue.popleft()
                if len(ticks) > CHUNK:
                    self.queue.appendleft((ticks[CHUNK:], received))
                    ticks = ticks[:CHUNK]
                self._received = received
                self._note_arrival(ticks[-1].ts)
                if self.recorder and not self.simulated:
                    self._record(ticks)
                for t in ticks:
                    self.engine.on_tick(t)
                self.last_tick_ts = max(self.last_tick_ts, ticks[-1].ts)
                self.ticks_seen += len(ticks)
                if self.queue or len(ticks) == CHUNK:
                    await asyncio.sleep(0)

    def _record(self, ticks: list[Tick]) -> None:
        d = trade_date(ticks[0].ts)
        if self.cfg.data.save_ticks or d == trade_date(now_utc()):   # today's are needed to recover
            self.recorder.write(d, ticks, time.monotonic())

    def _note_arrival(self, ts: float) -> None:
        now = self.now()
        delay = now - ts
        self.last_seen = self.last_beat = now
        slack = 0.1 * self.cfg.data.sim_speed if self.simulated else 0
        if delay <= self.cfg.data.max_latency_s + slack:
            self.lat.append(delay)
            if self.state != "live":
                self._recovered()
        elif self.state == "live":
            self.lat.append(delay)
            self._problem("delayed", f"Prices are {delay:.1f} s behind")

    # ================================================================== health
    def _problem(self, state: str, why: str) -> None:
        if self.state == state and self.detail == why:
            return
        was_ok = self.incident is None
        self.state, self.detail = state, why
        log.warning("feed %s: %s", state, why)
        if was_ok:
            self.incident = f"{state}: {why}"
            self.incidents += 1
            self.engine.data_gap(self.now())
            self.incident_told = self.ever_live or state == "error"
            if self.incident_told:
                self._system("error", "MARKET DATA PROBLEM",
                             f"{why}.\nSignals are suspended until live prices return.",
                             f"feed-{int(self.now())}")

    def _recovered(self) -> None:
        self.state = "live"
        if self.incident and self.incident_told:
            self._system("info", "MARKET DATA RESTORED", "Live prices are back. Signals resume.",
                         f"feed-ok-{int(self.now())}")
        self.incident, self.ever_live, self.incident_told = None, True, False

    async def _clock_loop(self) -> None:
        self._last_clock = self.now()
        while True:
            await asyncio.sleep(0.05)
            now, d = self.now(), self.cfg.data
            before, self._last_clock = self._last_clock, now
            if self.state in ("live", "delayed", "stale") and not self.queue:
                in_window = self.engine.win[0] <= now < self.engine.win[1]
                quiet = now - self.last_seen
                limit = d.stale_after_s if in_window else QUIET_PREMARKET_S
                limit += 0.1 * d.sim_speed if self.simulated else 0
                if self.state == "live" and (quiet > limit or now - self.last_beat > max(
                        limit, 20)):
                    self._problem("stale", f"No trades received for {quiet:.0f} s")
            if self.state == "live" and not self.queue:
                self.engine.on_clock(now - d.bar_close_grace_ms / 1000)
            elif self.incident and self.engine.win[0] <= now < self.engine.win[1]:
                self.bad_seconds += max(0.0, now - before)
            if self.engine.td and self.connected and not self.queue:
                if now >= self.engine.win[1] + 1 and self.summary is None and not self.engine.closed:
                    self.engine.on_clock(self.engine.win[1])
                    self._finish_session()
                elif self.summary and not self.summary_final and not self.engine.signaled:
                    self._finish_session(final=True)
            if not self.simulated and self._wanted():
                self._news(before, now)
                self._watch_connection(now)
            elif self.connected and not self.simulated:
                self.restart_feed()         # the day is over: disconnect

    def _watch_connection(self, now: float) -> None:
        """Speak up when the feed never comes up, not only when it drops."""
        if self.state == "live":
            self._down_since, self._down_alerted = None, False
        elif self._down_since is None:
            self._down_since = now
        elif now - self._down_since > 60 and not self._down_alerted and not self.incident_told:
            self._down_alerted = True
            self._system("error", "NOT RECEIVING PRICES",
                         f"No live prices for a minute ({self.state}: {self.detail}).\n"
                         "No signals can be generated.", f"down-{int(now)}")

    def _news(self, before: float, now: float) -> None:
        if int(now // 60) != int(before // 60) or not self.calendar.tried:
            t = asyncio.create_task(self.calendar.refresh())
            self.side.add(t)
            t.add_done_callback(self.side.discard)
        for e, m in self.calendar.due(before, now):
            self._system("news", f"NEWS IN {m} MINUTES", f"{e['currency']} {e['title']} at "
                         f"{fmt_et(e['ts'], False)}.\nExpect volatility and slippage.",
                         f"news-{e['title']}-{int(e['ts'])}-{m}")

    # ================================================================== events out
    def blocked_because(self, ev: Event) -> str | None:
        """The one gate every trading notification passes. None means it may be sent."""
        if self.busy_with_recovery:
            return "rebuilt from recorded data"
        a, b = self.engine.win
        if not a <= ev.ts <= b or ev.kind == "entry" and ev.ts >= b:
            return "outside the trading window"
        if self.state != "live":
            return f"market data {self.state}"
        age = self.now() - ev.ts
        limit = self.cfg.notify.max_event_age_s
        if self.simulated:
            limit += 0.1 * self.cfg.data.sim_speed
        if age > limit:
            return f"signal was {age:.0f} s old"
        return None

    def _on_event(self, ev: Event) -> None:
        if ev.kind in ("sweep", "bias"):
            return
        d, c = ev.data, self.cfg
        self._save(d, ev.ts, final=ev.kind in ("invalidated", "outcome", "entry"))
        if ev.kind not in messages.BUILD or d.get("blocked"):
            return
        if ev.kind == "armed" and c.ai.enabled and not self.simulated and self.state == "live":
            self.ask_ai(d)
        title, body = messages.BUILD[ev.kind](c.risk.instrument, d)
        gate = self.blocked_because(ev)
        if ev.kind == "invalidated":
            # Only worth saying if the user was told about the setup. A data problem or the end of
            # the session is itself the reason, so the data and window gates do not apply.
            if self.busy_with_recovery or not self.store.notified(self.run_id, d["id"]):
                return
            gate = None if abs(self.now() - ev.ts) < 30 else gate
        want = {"rr_wait": c.notify.notify_armed}.get(ev.kind)
        if want is None:
            want = getattr(c.notify, f"notify_{ev.kind}")
        self._notify(ev.kind, d["id"], ev.ts, title, body,
                     f"suppressed: {gate}" if gate else "sent" if want else "off in settings")

    def _notify(self, stage: str, sid: str, ts: float, title: str, body: str, status: str) -> None:
        kind = "" if self.run_id == "LIVE" else f"[{self.run_id.split('-')[0]}] "
        n = self.store.claim(self.run_id, sid, stage, ts, kind + title, body, status)
        if n is None or status != "sent":
            return
        log.info("notify %s %s", stage, sid)
        self.notifier.send(stage, kind + title, body, remote=self.run_id == "LIVE",
                           received=self._received or None,
                           done=lambda ch, ms: self.store.delivered(n, ch, ms))

    def _system(self, stage: str, title: str, body: str, key: str) -> None:
        self._notify(stage, key, self.now(), f"{self.cfg.risk.instrument} | {title}", body, "sent")

    def _save(self, d: dict, ts: float, final: bool) -> None:
        bars = None
        if final:
            e = self.engine
            rows = [b.to_list() for b in e.bars if b.ts >= d["sweep_bar"] - 1800]
            if e.builder.cur:
                rows.append(e.builder.cur.to_list())
            bars = {"bars": rows[-180:]}
        self.store.save_setup(self.run_id, self.cfg.risk.instrument, self.symbol_label(), d, ts, bars)

    # ================================================================== AI
    def ask_ai(self, d: dict) -> None:
        e = self.engine
        content = build_input(d, [b.to_list() for b in e.bars],
                              [l.to_dict() for l in e.book.levels.values()], e.bias_detail)
        run = self.run_id

        async def go() -> None:
            self.store.save_ai(run, d["id"], {"pending": True})
            self.store.save_ai(run, d["id"], await self.analyst.analyse(content))

        t = asyncio.create_task(go())
        self.side.add(t)
        t.add_done_callback(self.side.discard)

    # ================================================================== summary
    def _finish_session(self, final: bool = False) -> None:
        if self.engine.td is None:
            return
        day = str(self.engine.td)
        s = self.summarise(day)
        s["final"] = final or not self.engine.signaled
        first = self.summary is None
        self.summary, self.summary_final = s, s["final"]
        self.store.save_session(self.run_id, day, s)
        folder = data_dir() / "summaries"
        folder.mkdir(exist_ok=True)
        name = day if self.run_id == "LIVE" else self.run_id
        atomic_write(folder / f"{name}.md", summary_text(day, self.run_id, s))
        if first:
            self._system("info", "SESSION SUMMARY", f"{s['setups']} setups, {s['armed']} armed, "
                         f"{s['entries']} potential entries.\n{s['trades']} trades you confirmed, "
                         f"${s['pnl']:,.2f} per account.", f"summary-{day}")

    def summarise(self, day: str) -> dict:
        rows = [r for r in self.store.setups(run=self.run_id) if r["date"] == day]
        sims = [r["data"]["signal"]["sim"] for r in rows if r["data"].get("signal")]
        trades = [t for t in self.store.trades(self.run_id) if t["date"] == day]
        notes = [x for x in self.store.notifications(500, self.run_id)
                 if str(trade_date(x["ts"])) == day]
        reasons: dict[str, int] = {}
        for r in rows:
            if why := r["data"].get("reason"):
                reasons[why] = reasons.get(why, 0) + 1
        return {
            "setups": len(rows), "armed": sum(bool(r["data"]["armed_ts"]) for r in rows),
            "entries": len(sims),
            "sim_outcomes": {k: sum(x["outcome"] == k for x in sims)
                             for k in ("target", "stop", "time", "open", "unverified")},
            "sim_points": round(sum(x["points"] or 0 for x in sims
                                    if x["outcome"] != "unverified"), 2),
            "cancelled": reasons, "trades": len(trades),
            "pnl": round(sum(t["pnl_per_account"] or 0 for t in trades), 2),
            "suppressed": sum(x["status"].startswith("suppressed") for x in notes),
            "data_incidents": self.incidents, "data_bad_seconds": round(self.bad_seconds),
            "median_latency_ms": self.latency_ms(), "trades_received": self.ticks_seen,
        }

    # ================================================================== user actions
    def refresh_day(self) -> None:
        now = self.now()
        self._day_state = self.store.day_state(self.run_id, str(trade_date(now)))

    def _bias_changes(self) -> list[list]:
        """Today's manual overrides as [time, bias], so a restart does not forget them."""
        try:
            d = json.loads((data_dir() / "bias.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return d["changes"] if d.get("date") == str(trade_date(now_utc())) else []

    def set_bias(self, bias: str | None) -> None:
        self.engine.set_manual_bias(bias)
        if not self.simulated:
            atomic_write(data_dir() / "bias.json", json.dumps({
                "date": str(trade_date(now_utc())),
                "changes": [*self._bias_changes(), [self.engine.now, bias]]}))

    def apply_settings(self, new: Settings) -> bool:
        """Returns whether the feed restarts. Detection settings rebuild today from recorded data."""
        old = self.cfg
        restart = any(getattr(old, k) != getattr(new, k) for k in ("session", "strategy", "data")) \
            or old.risk.instrument != new.risk.instrument
        save_settings(new)
        for k in type(new).model_fields:
            setattr(self.cfg, k, getattr(new, k))
        self.calendar.cfg, self.analyst.cfg = self.cfg.news, self.cfg.ai
        if restart:
            self.restart_feed()
        return restart

    # ================================================================== views
    def latency_ms(self) -> float | None:
        return round(statistics.median(self.lat) * 1000, 1) if self.lat else None

    def symbol_label(self) -> str:
        root = self.cfg.risk.instrument
        d = self.engine.td or et(now_utc()).date()
        return self.cfg.data.symbol_override or display_symbol(root, d)

    def view(self) -> dict:
        e, now = self.engine, self.now()
        st = e.current_setup()
        others = [e.snapshot(x) for x in e.setups.values() if x and x is not st and x.state != "swept"]
        age = now - self.last_seen if self.last_seen else None
        return {
            "epoch": self.epoch, "version": __version__, "now": now, "wall": now_utc(),
            "mode": self.cfg.data.provider, "run": self.run_id, "simulated": self.simulated,
            "symbol": self.symbol_label(), "instrument": self.cfg.risk.instrument,
            "spec": {"point_value": SPECS[self.cfg.risk.instrument].point_value, "tick": 0.25},
            "price": e.price, "feed": {
                "state": self.state, "detail": self.detail, "latency_ms": self.latency_ms(),
                "last_trade_age": age, "ticks": self.ticks_seen, "late": e.builder.late_ticks,
                "incidents": self.incidents,
                "clock_warning": self.latency_ms() is not None and self.latency_ms() < -250},
            "phase": self.phase(), "window": [None if abs(x) == float("inf") else x for x in e.win],
            "bias": {"value": e.bias, "manual": e.manual_bias, "parts": e.bias_detail},
            "levels": [l.to_dict() for l in e.book.levels.values()
                       if l.status not in ("broken", "taken")] + e.book.provisional(),
            "setup": e.snapshot(st) if st else None, "others": others, "preview": e.preview(st),
            "track": e.track(), "min_rr": self.cfg.risk.min_rr,
            "ai": self.store.ai(self.run_id, st.id) if st and self.cfg.ai.enabled else None,
            "checklist": e.checklist(st if st and (st.active or st.state == "signaled" or
                                                   e.now - (st.end_ts or 0) < 180) else None),
            "atr": round(e.atr.value, 2), "bar": e.builder.cur.to_list() if e.builder.cur else None,
            "bars_total": len(e.bars),
            "day": {"trades": self._day_state.trades, "realized": self._day_state.realized,
                    "max_trades": self.cfg.risk.max_trades_per_day,
                    "max_loss": self.cfg.risk.max_daily_loss},
            "news": {"status": "off", "events": []} if self.simulated else self.calendar.view(now),
            "channels": self.notifier.last_errors, "summary": self.summary,
        }

    def snapshot_svg(self, run: str, sid: str) -> str | None:
        s = self.store.setup(run, sid)
        return chart.svg(s["symbol"], s["data"], s["chart"]["bars"]) if s and s["chart"] else None


def summary_text(day: str, run: str, s: dict) -> str:
    o = s["sim_outcomes"]
    note = "" if run == "LIVE" else \
        "\n> SIMULATED OR REPLAYED DATA. These numbers say nothing about real performance.\n"
    lat = f"{s['median_latency_ms']} ms" if s["median_latency_ms"] is not None else "not measured"
    return f"""# Session summary {day} ({run})
{note}
## Signals
- Setups detected: {s['setups']}
- Armed after a confirmed rejection: {s['armed']}
- Potential entries: {s['entries']}
- Suppressed notifications: {s['suppressed']}

## Hypothetical outcome of every potential entry
Target {o['target']}, stop {o['stop']}, closed on time {o['time']}, still open {o['open']}, \
unverified because of missing data {o['unverified']}. Net {s['sim_points']:+g} points per contract \
before costs.

## Trades you confirmed
{s['trades']} trades, ${s['pnl']:,.2f} per account after commission.

## Why setups were cancelled
{chr(10).join(f'- {k}: {v}' for k, v in s['cancelled'].items()) or '- none'}

## Data quality
- Trades received: {s['trades_received']:,}
- Median delay: {lat}
- Incidents: {s['data_incidents']} ({s['data_bad_seconds']} s without reliable data in session)
"""


__all__ = ["Runtime", "summary_text"]
