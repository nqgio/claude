"""Deterministic detection engine.

Bias -> liquidity sweep -> displacement -> Fibonacci -> equilibrium rejection -> retest -> entry.

Every decision uses only trades already received. The same code runs live, in simulation, in replay
and in the backtester. Long and short share one implementation: each side works in mirrored price
space (q = price for shorts, q = -price for longs), where every setup looks like a short.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from .bars import BAR, Atr, Bar, BarBuilder, Swing, Tick, find_pivot
from .config import Settings
from .contracts import TICK
from .levels import Level, LevelBook
from .risk import DayState, Plan, TradeSim, build_plan
from .timeutil import closed_reason, et, et_ts, trade_date

MODEL_NAMES = {"A": "Confirmed rejection, immediate retest",
               "B": "Confirmed rejection, delayed retest",
               "C": "Intracandle rejection"}
EPS = 1e-9
BIAS_MEMORY_BARS = 30


@dataclass
class Event:
    kind: str       # developing | armed | entry | rr_wait | invalidated | model | sweep | bias | outcome
    ts: float
    data: dict


@dataclass
class Breach:
    level: Level
    ts: float
    ext: float          # running extreme, q-space
    ext_bar: int
    ext_ts: float
    low: float          # lowest q since the extreme
    low_bar: int
    atr: float          # volatility as it was when the extreme printed
    body: float
    bars: int = 0


@dataclass
class Trigger:
    model: str
    ts: float
    price: float
    enabled: bool
    notified: bool
    plan: Plan
    sim: TradeSim
    seq: int            # engine trade counter, so the triggering trade is not reused


@dataclass
class Setup:
    id: str
    direction: str
    s: int
    levels: list[Level]
    ext: float
    ext_bar: int
    low: float
    low_bar: int
    atr: float
    body: float
    state: str = "swept"     # swept | fib | armed | signaled | invalidated | expired
    sweep_ts: float = 0.0
    disp: dict | None = None
    disp_ts: float | None = None
    touched_ts: float | None = None
    armed_ts: float | None = None
    rej_bar: Bar | None = None
    rej_index: int = -1
    post_low_high: float = float("-inf")  # highest q since the displacement low
    closes_above: int = 0
    in_zone: bool = False
    visit: str | None = None              # model that owns the current zone visit
    visit_deep: bool = False              # this visit reached the entry level
    rr_warned: bool = False
    rr_blocked: bool = False
    triggers: dict[str, Trigger] = field(default_factory=dict)
    signal: Trigger | None = None
    watching: bool = True                 # retest window still open
    reason: str | None = None
    end_ts: float | None = None
    bias: str = "Neutral"
    disp_index: int = -1
    leg_broken: bool = False              # price closed back through the leg, so it no longer
                                          # speaks for direction

    def p(self, q: float) -> float:
        return self.s * q

    def fib(self, r: float) -> float:
        """Fibonacci level in q-space: 0 = displacement extreme, 1 = sweep extreme."""
        return self.low + r * (self.ext - self.low)

    @property
    def level(self) -> Level:
        return max(self.levels, key=lambda l: (l.rank, self.s * l.price))

    @property
    def active(self) -> bool:
        return self.state in ("swept", "fib", "armed")


class Engine:
    def __init__(self, cfg: Settings, emit: Callable[[Event], None],
                 day_state: Callable[[], DayState] = DayState) -> None:
        self.cfg, self.emit, self.day_state = cfg, emit, day_state
        self.builder = BarBuilder()
        self.book = LevelBook(cfg.session, cfg.strategy)
        self.atr = Atr(cfg.strategy.atr_period)
        self.bars: list[Bar] = []
        self.swings: list[Swing] = []
        self.td: date | None = None
        self.closed: str | None = None
        self.win = (float("inf"), float("-inf"))
        self.sim_exit = float("inf")
        self.session_over = False
        self.now = 0.0
        self.seq = 0
        self.price: float | None = None
        self.bias = "Neutral"
        self.bias_detail: list[dict] = []
        self.manual_bias: str | None = None
        self.breaches: dict[str, list[Breach]] = {"short": [], "long": []}
        self.setups: dict[str, Setup | None] = {"short": None, "long": None}
        self.signaled: list[Setup] = []     # signalled setups still watched or with an open sim
        self.history: list[Setup] = []      # every setup of the day that reached displacement
        self.last_sweep: tuple[int, int] | None = None   # (s, bar index)
        self.sim_opts: dict = {}            # delay/slippage; used by the backtester

    # ================================================================== input
    def warmup(self, bars: list[Bar]) -> None:
        """Load closed historical bars: levels, swings and volatility only, never setups."""
        for b in bars:
            if self.bars and b.ts <= self.bars[-1].ts:
                continue
            self.now = b.ts + BAR
            self._day(b.ts)
            self.book.on_time(b.ts)
            for side, px in (("high", b.h), ("low", b.l)):
                self.book.breach(side, px, TICK, b.ts, "taken")
            self.price = b.c
            self._close_bar(b, detect=False)
            self.builder.last_closed_ts = b.ts

    def on_tick(self, t: Tick) -> None:
        self.seq += 1
        closed, ok = self.builder.on_tick(t)
        if closed is not None:
            self.now = max(self.now, closed.ts + BAR)
            self._close_bar(closed)
        if not ok:
            return
        self.now = max(self.now, t.ts)
        if self.builder.cur.v == t.size:        # first trade of a new bar
            self._day(t.ts)
            self.book.on_time(t.ts)
        self.price = p = t.price
        if t.ts >= self.win[1] and not self.session_over:
            self.end_session(t.ts)
        live = self.win[0] <= t.ts < self.win[1]
        if p >= self.book.next_up + EPS or p <= self.book.next_dn - EPS:
            self._breach(p, t.ts, live)
        if live:
            for d, s in (("short", 1), ("long", -1)):
                self._side_tick(d, s, s * p, t.ts)
        for st in list(self.signaled):
            self._signaled_tick(st, st.s * p, p, t.ts, live)

    def on_clock(self, now: float) -> None:
        """Close bars and end the session by time when no trade arrives to do it."""
        if (b := self.builder.on_clock(now)) is not None:
            self.now = max(self.now, b.ts + BAR)
            self._close_bar(b)
        if now >= self.win[1] and not self.session_over:
            self.end_session(self.win[1])

    # ================================================================== day / session
    def _day(self, ts: float) -> None:
        td = trade_date(ts)
        if td == self.td:
            return
        self.td = td
        c = self.cfg.session
        self.closed = closed_reason(td, c.extra_closed_dates)
        self.win = (float("inf"), float("-inf")) if self.closed else \
            (et_ts(td, c.signal_start), et_ts(td, c.signal_end))
        self.sim_exit = et_ts(td, c.sim_exit_time)
        self.session_over = bool(self.closed)
        self.breaches = {"short": [], "long": []}
        self.setups = {"short": None, "long": None}
        self.signaled, self.history = [], []
        self.swings, self.last_sweep = [], None
        self.bars = self.bars[-300:]

    def end_session(self, ts: float) -> None:
        self.session_over = True
        self.cancel_all("Trading session ended", ts)

    def cancel_all(self, reason: str, ts: float) -> None:
        for d in ("short", "long"):
            self.breaches[d].clear()
            if st := self.setups[d]:
                self._kill(st, reason, ts)
        for st in self.signaled:
            st.watching = False

    def data_gap(self, ts: float) -> None:
        """Trades were missed: nothing in progress can be trusted any more."""
        self.cancel_all("Market data was delayed or disconnected", ts)
        for st in list(self.signaled):
            for tr in st.triggers.values():
                if not tr.sim.done:
                    tr.sim.close(tr.sim.last, ts, "unverified")
            self._finish(st, ts)

    def set_manual_bias(self, bias: str | None) -> None:
        self.manual_bias = bias
        self._update_bias(self.now)
        for d in ("short", "long"):
            st = self.setups[d]
            if st and st.state in ("fib", "armed") and (why := self._bias_block(st)):
                self._kill(st, why, self.now)

    # ================================================================== bar close
    def _close_bar(self, b: Bar, detect: bool = True) -> None:
        self._day(b.ts)
        self.bars.append(b)
        i = len(self.bars) - 1
        for sw in find_pivot(self.bars[-(2 * self.cfg.strategy.structure_swing_strength + 1):],
                             self.cfg.strategy.structure_swing_strength):
            self.swings.append(sw)
        # A setup's reference volatility excludes the bar being judged, so sides run first.
        if detect and self.win[0] <= b.ts < self.win[1]:
            for st in self.history:
                if not st.leg_broken and st.s * b.c > st.fib(self.cfg.strategy.fib_zone_top) + EPS:
                    st.leg_broken = True
            self._update_bias(b.ts + BAR)
            for d, s in (("short", 1), ("long", -1)):
                self._side_close(d, s, b, i)
        self.atr.add(b)
        self.book.on_bar(b)
        self._update_bias(b.ts + BAR)

    # ================================================================== sweeps
    def _breach(self, price: float, ts: float, live: bool) -> None:
        for side, d, s in (("high", "short", 1), ("low", "long", -1)):
            margin = self.cfg.strategy.sweep_min_ticks * TICK
            hit = self.book.breach(side, price, margin, ts, "breached" if live else "taken")
            if live:
                bar, q = self.builder.cur.ts, s * price
                self.breaches[d] += [Breach(l, ts, q, bar, ts, q, bar, self.atr.value,
                                            self.atr.avg_body) for l in hit]

    def _side_tick(self, d: str, s: int, q: float, ts: float) -> None:
        for b in self.breaches[d]:
            if q > b.ext:
                b.ext = b.low = q
                b.ext_bar = b.low_bar = self.builder.cur.ts
                b.ext_ts, b.atr, b.body = ts, self.atr.value, self.atr.avg_body
            elif q < b.low:
                b.low, b.low_bar = q, self.builder.cur.ts
        st = self.setups[d]
        if st is not None:
            self._setup_tick(st, q, ts)

    def _side_close(self, d: str, s: int, b: Bar, i: int) -> None:
        qc, end = s * b.c, b.ts + BAR
        st = self.setups[d]
        if st is not None:
            self._setup_close(st, b, i)
        keep = []
        for br in self.breaches[d]:
            br.bars += 1
            if qc < s * br.level.price:
                br.level.status = "swept"
                self._on_sweep(d, s, br, i, end)
            elif br.bars >= self.cfg.strategy.sweep_reclaim_bars:
                br.level.status = "broken"
            else:
                keep.append(br)
        self.breaches[d] = keep
        st = self.setups[d]
        if st is not None and st.state == "swept":
            self._try_displacement(st, b, i)

    def _on_sweep(self, d: str, s: int, br: Breach, i: int, ts: float) -> None:
        self.last_sweep = (s, i)
        self.emit(Event("sweep", ts, {"direction": d, "level": br.level.to_dict(),
                                      "extreme": s * br.ext, "extreme_ts": br.ext_ts}))
        st = self.setups[d]
        if st is None:
            sid = f"{self.td}-{'S' if s > 0 else 'L'}-{et(br.ext_bar):%H%M}"
            self.setups[d] = Setup(sid, d, s, [br.level], br.ext, br.ext_bar, br.low, br.low_bar,
                                   br.atr, br.body, sweep_ts=br.ext_ts)
        elif st.state == "swept":
            st.levels.append(br.level)

    # ================================================================== displacement
    def _try_displacement(self, st: Setup, b: Bar, i: int) -> None:
        c, s = self.cfg.strategy, st.s
        qc = s * b.c
        level_q = max(s * l.price for l in st.levels)
        st.closes_above = st.closes_above + 1 if qc >= level_q else 0
        leg_bars = [x for x in self.bars[-(c.disp_max_bars + 2):] if x.ts >= st.ext_bar]
        if st.closes_above >= c.sweep_reclaim_bars or len(leg_bars) > c.disp_max_bars:
            self.setups[st.direction] = None    # sweep led nowhere; no setup ever formed
            return
        d = self.measure_displacement(st, leg_bars)
        if not d["passed"] or qc >= level_q:
            return
        st.disp, st.disp_ts, st.state = d, b.ts + BAR, "fib"
        st.id = f"{self.td}-{'S' if s > 0 else 'L'}-{et(st.ext_bar):%H%M}"
        st.disp_index = i
        self.history.append(st)
        self._update_bias(b.ts + BAR)
        st.bias = self.bias
        side = "high" if s > 0 else "low"
        self.book.add_swing(side, st.p(st.ext), b.ts + BAR, st.ext_bar)
        # Bias is judged when the rejection confirms; a leg that starts against it may still turn it.
        self.emit(Event("developing", b.ts + BAR,
                        self.snapshot(st) | {"blocked": self._bias_block(st)}))

    def measure_displacement(self, st: Setup, leg: list[Bar]) -> dict:
        """Five measurements of the move away from the sweep. Size is mandatory."""
        c, s = self.cfg.strategy, st.s
        leg_atr, body_mult = c.displacement()
        atr, avg_body = max(st.atr, TICK), max(st.body, TICK)
        size = st.ext - st.low
        closes = [s * x.c for x in leg]
        withs = [x for x in leg if s * x.c < s * x.o]
        best = max(withs, key=lambda x: x.body, default=None)
        body = best.body if best else 0.0
        ratio = body / best.rng if best and best.rng else 0.0
        path = (st.ext - closes[0]) + sum(abs(a - b) for a, b in zip(closes, closes[1:]))
        eff = (st.ext - closes[-1]) / path if path > 0 else 0.0
        run = longest = 0
        for x in leg:
            run = run + 1 if s * x.c < s * x.o else 0
            longest = max(longest, run)
        kind = "low" if s > 0 else "high"
        ref = next((sw for sw in reversed(self.swings)
                    if sw.kind == kind and sw.ts < st.ext_bar and s * sw.price < st.ext), None)
        broke = ref is not None and closes[-1] < s * ref.price
        crit = [
            {"name": "Move vs recent volatility", "ok": size >= leg_atr * atr,
             "value": f"{size / atr:.1f}x ATR (need {leg_atr:g}x)"},
            {"name": "Candle body size", "ok": body >= body_mult * avg_body and
             ratio >= c.disp_body_ratio, "value": f"{body / avg_body:.1f}x average body"},
            {"name": "Directional momentum", "ok": eff >= c.disp_efficiency,
             "value": f"{eff:.0%} efficient"},
            {"name": "Consecutive candles", "ok": longest >= c.disp_consecutive or
             body >= 2 * avg_body, "value": f"{longest} in a row"},
            {"name": "Nearby structure broken", "ok": broke,
             "value": f"swing {kind} {ref.price:,.2f}" if ref else "no prior swing"},
        ]
        score = sum(x["ok"] for x in crit)
        return {"criteria": crit, "score": score, "size": size, "atr": atr,
                "passed": crit[0]["ok"] and size >= c.disp_min_points and score >= c.disp_min_score}

    # ================================================================== fib -> rejection
    def _setup_tick(self, st: Setup, q: float, ts: float) -> None:
        c = self.cfg.strategy
        if q > st.ext + EPS:
            if st.state == "swept":     # still running: the sweep simply extends
                st.ext = st.low = q
                st.ext_bar = st.low_bar = self.builder.cur.ts
                st.sweep_ts, st.atr, st.body = ts, self.atr.value, self.atr.avg_body
                return
            side = "high" if st.s > 0 else "low"
            return self._kill(st, f"Price broke the original sweep {side}", ts)
        if st.state == "swept":
            if q < st.low:
                st.low, st.low_bar = q, self.builder.cur.ts
        elif st.state == "fib":
            if q < st.low - EPS:        # new displacement extreme: redraw, start over
                st.low, st.low_bar = q, self.builder.cur.ts
                st.touched_ts, st.post_low_high, st.in_zone = None, q, False
            else:
                st.post_low_high = max(st.post_low_high, q)
                st.in_zone = st.fib(c.fib_equilibrium) - EPS <= q <= st.fib(c.fib_zone_top) + EPS
                if st.touched_ts is None and q >= st.fib(c.fib_equilibrium) - EPS:
                    st.touched_ts = ts
        elif st.state == "armed":
            st.post_low_high = max(st.post_low_high, q)
            if c.cancel_on_target_before_entry and q <= st.low + EPS:
                return self._kill(st, "Target reached before an entry", ts)
            self._entry_tick(st, q, ts)

    def _setup_close(self, st: Setup, b: Bar, i: int) -> None:
        c = self.cfg.strategy
        qc, end = st.s * b.c, b.ts + BAR
        if st.state not in ("fib", "armed"):
            return
        if c.cancel_on_close_beyond_zone and qc > st.fib(c.fib_zone_top) + EPS:
            return self._kill(st, f"Price closed beyond {c.fib_zone_top:g}", end)
        if st.state == "fib":
            if st.touched_ts is not None and qc < st.fib(c.fib_equilibrium) - EPS:
                if why := self._bias_block(st):
                    return self._kill(st, why, end)
                st.state, st.armed_ts, st.rej_bar, st.rej_index = "armed", end, b, i
                st.in_zone, st.bias = False, self.bias
                return self.emit(Event("armed", end, self.snapshot(st)))
            if end - st.disp_ts >= c.setup_max_age_bars * BAR:
                self._kill(st, "Setup expired without a rejection", end, "expired")
        elif i - st.rej_index >= c.retest_max_bars:
            self._kill(st, "Reward-to-risk stayed below your minimum" if st.rr_blocked else
                       f"No retest within {c.retest_max_bars} candles", end, "expired")

    # ================================================================== entry models
    def _entry_tick(self, st: Setup, q: float, ts: float) -> None:
        """Runs per trade once a rejection is confirmed, so intrabar order is always real."""
        c = self.cfg.strategy
        eq, top, need = st.fib(c.fib_equilibrium), st.fib(c.fib_zone_top), st.fib(c.entry_fib)
        n = len(self.bars) - st.rej_index          # 1 = the candle right after the rejection
        st.in_zone = eq - EPS <= q <= top + EPS
        if st.in_zone:
            if st.visit is None:
                st.visit = "A" if n == 1 else "B"
            if q >= need - EPS:
                st.visit_deep = True
                if st.visit not in st.triggers:
                    self._trigger(st, st.visit, q, ts)
        elif st.visit is not None and q < eq - c.model_c_exit_ticks * TICK - EPS:
            if st.visit_deep and "C" not in st.triggers and st.watching:
                self._trigger(st, "C", q, ts)
            st.visit, st.visit_deep = None, False

    def plan_for(self, st: Setup, q: float) -> Plan:
        r = self.cfg.risk
        stop = st.ext + r.stop_buffer
        if r.stop_mode == "structure":
            stop = min(stop, max(st.post_low_high, st.fib(self.cfg.strategy.fib_zone_top))
                       + r.stop_buffer)
        tp1, side = st.p(st.low), "low" if st.s > 0 else "high"
        lv = self.book.next_beyond(side, tp1)
        if lv and abs(lv.price - tp1) > r.max_tp2_extension * (st.ext - st.low):
            lv = None
        return build_plan(st.direction, st.p(q), st.p(stop), tp1, f"Displacement {side}",
                          lv.price if lv else None, lv.label if lv else None, r, self.day_state())

    def _trigger(self, st: Setup, model: str, q: float, ts: float) -> None:
        c = self.cfg.strategy
        enabled = getattr(c, f"model_{model.lower()}")
        plan = self.plan_for(st, q)
        if not plan.rr_ok and c.low_rr_action != "warn":
            if not enabled or st.signal:
                return
            st.rr_blocked = True
            if c.low_rr_action == "cancel":
                return self._kill(st, f"Reward-to-risk 1:{plan.rr:.2f} is below your minimum", ts)
            if not st.rr_warned:
                st.rr_warned = True
                self.emit(Event("rr_wait", ts, self.snapshot(st) | {
                    "plan": plan.to_dict(), "price": st.p(q), "model": model}))
            return
        first = enabled and st.signal is None
        tr = Trigger(model, ts, st.p(q), enabled, first, plan,
                     TradeSim(plan, ts, exit_ts=self.sim_exit, **self.sim_opts), self.seq)
        st.triggers[model] = tr
        if st not in self.signaled:
            self.signaled.append(st)
        if first:
            st.signal, st.state = tr, "signaled"
            self.setups[st.direction] = None
            self.breaches[st.direction].clear()
            self.emit(Event("entry", ts, self.snapshot(st) | {"price": st.p(q), "model": model}))
        else:                                       # same opportunity: record, do not alert
            self.emit(Event("model", ts, self.snapshot(st) | {"price": st.p(q), "model": model}))

    def _signaled_tick(self, st: Setup, q: float, price: float, ts: float, live: bool) -> None:
        for tr in st.triggers.values():
            if tr.seq < self.seq:
                tr.sim.on_tick(price, ts)
        if st.state == "signaled" and st.watching and self.seq > st.signal.seq:
            c, n = self.cfg.strategy, len(self.bars) - st.rej_index
            if not live or n > c.retest_max_bars or q > st.ext or q <= st.low:
                st.watching = False
            else:
                self._entry_tick(st, q, ts)
        if not (st.state == "armed" or st.watching and st.state == "signaled") \
                and all(t.sim.done for t in st.triggers.values()):
            self._finish(st, ts)

    def _finish(self, st: Setup, ts: float) -> None:
        if st in self.signaled:
            self.signaled.remove(st)
            st.watching = False
            if st.end_ts is None:
                st.end_ts = ts
            self.emit(Event("outcome", ts, self.snapshot(st)))

    def _kill(self, st: Setup, reason: str, ts: float, state: str = "invalidated") -> None:
        was = st.state
        st.state, st.reason, st.end_ts, st.watching = state, reason, ts, False
        if self.setups[st.direction] is st:
            self.setups[st.direction] = None
        if was in ("fib", "armed"):
            self.emit(Event("invalidated", ts, self.snapshot(st) | {"was": was}))

    # ================================================================== bias
    def _standing_leg(self) -> Setup | None:
        """The displacement that currently speaks for direction. A counter-move inside a leg that is
        still intact is only its retracement, so it does not take over."""
        i, cur = len(self.bars) - 1, None
        for st in self.history:
            alive = st.active or st.state == "signaled" and st.watching
            if st.leg_broken or not alive and i - st.disp_index > BIAS_MEMORY_BARS:
                continue
            if cur is None or cur.s == st.s:
                cur = st
        return cur

    def _update_bias(self, ts: float) -> None:
        i = len(self.bars) - 1
        leg = self._standing_leg()
        hi = [s.price for s in self.swings if s.kind == "high"][-2:]
        lo = [s.price for s in self.swings if s.kind == "low"][-2:]
        parts: list[dict] = []

        def part(name: str, value: int, text: str) -> None:
            parts.append({"name": name, "value": value, "text": text})

        if len(hi) == 2 and len(lo) == 2:
            hh, hl = hi[1] > hi[0], lo[1] > lo[0]
            v = 2 if hh and hl else -2 if hi[1] < hi[0] and lo[1] < lo[0] else 0
            part("Structure", v, f"{'Higher' if hh else 'Lower'} high, "
                                 f"{'higher' if hl else 'lower'} low")
            if self.bars:
                c = self.bars[-1].c
                v = -1 if c < lo[1] else 1 if c > hi[1] else 0
                part("Break of structure", v, ["Below the last swing low", "Inside the last swings",
                                               "Above the last swing high"][v + 1])
        if leg:
            part("Recent displacement", -2 * leg.s, "Bearish" if leg.s > 0 else "Bullish")
        recent = self.last_sweep and i - self.last_sweep[1] <= BIAS_MEMORY_BARS
        if leg or recent:       # every leg began with a sweep, so a standing leg brings its own
            s = leg.s if leg else self.last_sweep[0]
            part("Failed breakout", -s, "Buy-side swept" if s > 0 else "Sell-side swept")
        score = sum(p["value"] for p in parts)
        auto = "Bullish" if score >= 2 else "Bearish" if score <= -2 else "Neutral"
        new = self.manual_bias or auto
        self.bias_detail = parts
        if new != self.bias:
            self.bias = new
            self.emit(Event("bias", ts, {"bias": new, "manual": bool(self.manual_bias)}))

    def _bias_block(self, st: Setup) -> str | None:
        want, against = ("Bearish", "Bullish") if st.s > 0 else ("Bullish", "Bearish")
        f = self.cfg.strategy.bias_filter
        if f == "off" or self.bias == want or (f == "not_against" and self.bias != against):
            return None
        return f"Directional bias is {self.bias}, against this {st.direction}"

    # ================================================================== views
    def snapshot(self, st: Setup) -> dict:
        c = self.cfg.strategy
        ratios = (1.0, 0.79, c.fib_zone_top, (c.fib_equilibrium + c.fib_zone_top) / 2,
                  c.fib_equilibrium, 0.0)
        eq, top = st.p(st.fib(c.fib_equilibrium)), st.p(st.fib(c.fib_zone_top))
        sig = st.signal
        return {
            "id": st.id, "date": str(self.td), "direction": st.direction, "state": st.state,
            "sweep_level": st.level.to_dict(), "all_levels": [l.label for l in st.levels],
            "sweep_price": st.p(st.ext), "sweep_ts": st.sweep_ts, "sweep_bar": st.ext_bar,
            "disp_price": st.p(st.low), "disp_bar": st.low_bar, "disp_ts": st.disp_ts,
            "displacement": st.disp, "fib": [[r, st.p(st.fib(r))] for r in ratios],
            "equilibrium": eq, "zone": [eq, top], "touched_ts": st.touched_ts,
            "in_zone": st.in_zone, "armed_ts": st.armed_ts, "bias": st.bias,
            "rejection": st.rej_bar.to_list() if st.rej_bar else None,
            "signal": self._trig(sig) if sig else None,
            "triggers": {m: self._trig(t) for m, t in st.triggers.items()},
            "reason": st.reason, "end_ts": st.end_ts, "checklist": self.checklist(st),
        }

    @staticmethod
    def _trig(t: Trigger) -> dict:
        return {"model": t.model, "model_name": MODEL_NAMES[t.model], "ts": t.ts, "price": t.price,
                "enabled": t.enabled, "notified": t.notified, "plan": t.plan.to_dict(),
                "sim": t.sim.to_dict()}

    def checklist(self, st: Setup | None) -> list[dict]:
        """done = green, developing = yellow, failed = red, pending = grey."""
        if st is None:
            bias = "pending" if self.bias == "Neutral" else "done"
            return [{"label": f"{self.bias} bias" if bias == "done" else "Directional bias",
                     "state": bias}] + [{"label": x, "state": "pending"} for x in (
                         "Liquidity swept", "Displacement", "Fibonacci established",
                         "Equilibrium reached", "Rejection confirmed", "Retest",
                         "Potential entry")]
        short = st.s > 0
        dead = st.state in ("invalidated", "expired")
        want = "Bearish" if short else "Bullish"
        fib, armed = st.disp is not None, st.armed_ts is not None
        entry, touched = st.signal is not None, st.touched_ts is not None
        steps = [
            (f"{self.bias} bias", self.bias == want, True),
            (f"{'Buy' if short else 'Sell'}-side liquidity swept", True, True),
            (f"{want} displacement", fib, True),
            ("Fibonacci established", fib, False),
            ("Equilibrium reached", touched, fib),
            ("Rejection confirmed", armed, touched),
            ("Retest" if entry else "Waiting for retest", entry or st.rr_warned, armed),
            ("Potential entry", entry, st.rr_warned),
        ]
        out, failed = [], False
        for label, ok, developing in steps:
            state = "done" if ok else "developing" if developing else "pending"
            if dead and not ok:
                state = "pending" if failed else "failed"
                failed = True
            out.append({"label": label, "state": state})
        return out

    def preview(self, st: Setup | None) -> dict | None:
        """What the trade would look like if price reached the entry level now. Not a signal."""
        if st is None or st.state not in ("fib", "armed"):
            return None
        q = st.fib(self.cfg.strategy.entry_fib)
        return self.plan_for(st, q).to_dict() | {"price": st.p(q)}

    def track(self) -> list[dict]:
        """Key moments of every setup today, for the session timeline."""
        return [{"id": x.id, "direction": x.direction, "state": x.state, "sweep": x.sweep_ts,
                 "armed": x.armed_ts, "entry": x.signal.ts if x.signal else None, "end": x.end_ts}
                for x in self.history]

    def current_setup(self) -> Setup | None:
        """The setup worth showing: the furthest along, else the most recent."""
        live = [x for x in self.setups.values() if x] + \
               [x for x in self.signaled if x.state == "signaled"]
        order = {"swept": 0, "fib": 1, "armed": 2, "signaled": 3}
        if live:
            return max(live, key=lambda x: (order.get(x.state, 0), x.sweep_ts))
        return self.history[-1] if self.history else None
