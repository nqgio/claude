"""Trade plan arithmetic: stops, targets, reward-to-risk and position size."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from .config import RiskCfg
from .contracts import SPECS, TICK


@dataclass
class DayState:
    """From trades the user confirmed by hand. Alerts alone never count as trades."""
    trades: int = 0
    realized: float = 0.0   # dollars per account


@dataclass
class Plan:
    direction: str
    entry: float
    stop: float
    tp1: float
    tp1_label: str
    tp2: float | None
    tp2_label: str | None
    risk_pts: float
    reward1_pts: float
    reward2_pts: float | None
    rr1: float
    rr2: float | None
    rr: float                 # the ratio the minimum is applied to
    target: float             # the target that ratio uses
    contracts: int            # per account
    risk_usd: float           # per account, for `contracts`
    reward1_usd: float
    reward2_usd: float | None
    one_lot_risk_usd: float
    accounts: int
    total_risk_usd: float
    rr_ok: bool
    no_trade: str | None

    def to_dict(self) -> dict:
        return asdict(self)


def build_plan(direction: str, entry: float, stop: float, tp1: float, tp1_label: str,
               tp2: float | None, tp2_label: str | None, cfg: RiskCfg, day: DayState) -> Plan:
    s = 1 if direction == "short" else -1
    # Round the stop away from price, never towards it.
    stop = s * math.ceil(round(s * stop / TICK, 6)) * TICK
    pv = SPECS[cfg.instrument].point_value
    risk = s * (stop - entry)
    r1 = s * (entry - tp1)
    r2 = s * (entry - tp2) if tp2 is not None else None
    rr1 = r1 / risk if risk > 0 else 0.0
    rr2 = r2 / risk if r2 is not None and risk > 0 else None
    use2 = cfg.rr_target == "tp2" and rr2 is not None
    rr, target = (rr2, tp2) if use2 else (rr1, tp1)
    one = risk * pv
    budget = min(cfg.max_risk_per_trade, cfg.max_daily_loss - max(0.0, -day.realized))
    # Floor, never round up; epsilon only absorbs binary float noise.
    n = min(cfg.max_contracts, math.floor(budget / one + 1e-9)) if one > 0 and budget > 0 else 0
    why = None
    if risk <= 0:
        why, n = "Price is already beyond the stop", 0
    elif day.trades >= cfg.max_trades_per_day:
        why, n = f"Daily limit of {cfg.max_trades_per_day} trades reached", 0
    elif budget <= 0:
        why, n = "Daily loss limit reached", 0
    elif n < 1:
        why = f"One {cfg.instrument} risks ${one:,.2f}, above your ${budget:,.2f} limit"
    return Plan(direction, entry, stop, tp1, tp1_label, tp2, tp2_label, risk, r1, r2, rr1, rr2, rr,
                target, n, n * one, n * r1 * pv, None if r2 is None else n * r2 * pv, one,
                cfg.accounts, n * one * cfg.accounts, rr + 1e-9 >= cfg.min_rr, why)


class TradeSim:
    """Follows one hypothetical trade tick by tick.

    Conservative fills: a target needs a trade one tick *through* it, a stop fills at the worse of
    the stop and the traded price. `slip` is adverse points on market fills (entry, stop, time).
    """

    def __init__(self, plan: Plan, ts: float, *, delay_s: float = 0.0, slip: float = 0.0,
                 exit_at: str = "target", exit_ts: float = float("inf")) -> None:
        self.plan, self.slip, self.exit_ts = plan, slip, exit_ts
        self.s = 1 if plan.direction == "short" else -1
        self.signal_ts, self.fill_after = ts, ts + delay_s
        self.target = plan.tp1 if exit_at == "tp1" else plan.target
        self.entry: float | None = None
        self.entry_ts: float | None = None
        self.exit: float | None = None
        self.exit_time: float | None = None
        self.outcome = "open"      # open | target | stop | time | missed | unverified
        self.tp1_hit = False
        self.mfe = self.mae = 0.0  # points, both >= 0
        self.last = plan.entry
        if delay_s == 0:
            self._fill(plan.entry, ts)

    def _fill(self, price: float, ts: float) -> None:
        self.entry, self.entry_ts = price - self.s * self.slip, ts

    @property
    def done(self) -> bool:
        return self.outcome != "open"

    def on_tick(self, price: float, ts: float) -> None:
        if self.done:
            return
        s = self.s
        if ts >= self.exit_ts:
            return self.close(self.last, self.exit_ts, "time")
        self.last = price
        if self.entry is None:
            if s * price >= s * self.plan.stop or s * price <= s * self.target:
                self.outcome, self.exit_time = "missed", ts
            elif ts >= self.fill_after:
                self._fill(price, ts)
            return
        move = s * (self.entry - price)
        if move > self.mfe:
            self.mfe = move
        elif -move > self.mae:
            self.mae = -move
        if s * price >= s * self.plan.stop:
            worse = max(s * price, s * self.plan.stop) * s
            self._exit(worse + s * self.slip, ts, "stop")
        else:
            if not self.tp1_hit and s * price <= s * self.plan.tp1 - TICK:
                self.tp1_hit = True
            if s * price <= s * self.target - TICK:
                self._exit(self.target, ts, "target")

    def close(self, price: float, ts: float, why: str) -> None:
        if self.done:
            return
        if self.entry is None:
            self.outcome, self.exit_time = "missed", ts
        else:
            self._exit(price + self.s * self.slip, ts, why)

    def _exit(self, price: float, ts: float, why: str) -> None:
        self.exit, self.exit_time, self.outcome = price, ts, why

    @property
    def points(self) -> float | None:
        return None if self.exit is None or self.entry is None else self.s * (self.entry - self.exit)

    def to_dict(self) -> dict:
        return {"outcome": self.outcome, "entry": self.entry, "entry_ts": self.entry_ts,
                "exit": self.exit, "exit_ts": self.exit_time, "points": self.points,
                "tp1_hit": self.tp1_hit, "mfe": self.mfe, "mae": self.mae, "target": self.target}
