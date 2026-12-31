"""All user-adjustable settings. Persisted as JSON; secrets live in the OS credential store."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class _S(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)


class SessionCfg(_S):
    """All times are US Eastern; daylight saving is handled by the tz database."""
    app_start: str = Field("09:00", pattern=HHMM)
    signal_start: str = Field("09:30", pattern=HHMM)
    signal_end: str = Field("11:00", pattern=HHMM)
    sim_exit_time: str = Field("12:00", pattern=HHMM)  # simulated outcomes are closed here
    asia_start: str = Field("20:00", pattern=HHMM)
    asia_end: str = Field("00:00", pattern=HHMM)
    london_start: str = Field("02:00", pattern=HHMM)
    london_end: str = Field("05:00", pattern=HHMM)
    premarket_start: str = Field("04:00", pattern=HHMM)
    premarket_end: str = Field("09:30", pattern=HHMM)
    prev_day_basis: Literal["globex", "rth"] = "globex"  # 18:00-17:00 or 09:30-16:15
    extra_closed_dates: list[str] = []

    @model_validator(mode="after")
    def _order(self):
        if not self.app_start <= self.signal_start < self.signal_end <= self.sim_exit_time:
            raise ValueError("need app_start <= signal_start < signal_end <= sim_exit_time")
        return self


class StrategyCfg(_S):
    # --- liquidity sweep
    use_prev_day: bool = True
    use_asia: bool = True
    use_london: bool = True
    use_premarket: bool = True
    use_swings: bool = True
    use_equal_levels: bool = True
    liquidity_swing_strength: int = Field(5, ge=2, le=20)   # bars each side of a liquidity swing
    structure_swing_strength: int = Field(3, ge=1, le=10)   # bars each side of a structure swing
    equal_level_tolerance: float = Field(3.0, ge=0, le=50)  # points
    sweep_min_ticks: int = Field(1, ge=1, le=40)
    sweep_reclaim_bars: int = Field(3, ge=1, le=30)         # must close back inside within N candles
    # --- displacement
    displacement_sensitivity: Literal["low", "normal", "high", "custom"] = "normal"
    disp_leg_atr: float = Field(2.0, ge=0.25, le=15)        # leg size / ATR
    disp_body_mult: float = Field(1.2, ge=0.25, le=10)      # biggest body / average body
    disp_body_ratio: float = Field(0.55, ge=0.1, le=1)      # body / range of that candle
    disp_efficiency: float = Field(0.5, ge=0.1, le=1)       # net move / total path
    disp_consecutive: int = Field(2, ge=1, le=10)
    disp_min_score: int = Field(4, ge=1, le=5)              # criteria passed out of 5
    disp_min_points: float = Field(0.0, ge=0, le=500)       # smallest leg in points; 0 = off
    disp_max_bars: int = Field(15, ge=1, le=60)             # candles from sweep extreme
    atr_period: int = Field(14, ge=2, le=100)
    # --- Fibonacci
    fib_equilibrium: float = Field(0.5, ge=0.3, le=0.7)
    fib_zone_top: float = Field(0.705, ge=0.5, le=0.95)
    entry_fib: float = Field(0.5, ge=0.3, le=0.95)          # how deep the retest must reach
    # --- entry models
    model_a: bool = True
    model_b: bool = True
    model_c: bool = True
    retest_max_bars: int = Field(5, ge=1, le=60)
    model_c_exit_ticks: int = Field(0, ge=0, le=40)         # extra ticks beyond equilibrium for C
    # --- bias
    bias_filter: Literal["off", "not_against", "strict"] = "not_against"
    # --- invalidation
    cancel_on_close_beyond_zone: bool = True
    cancel_on_target_before_entry: bool = True
    setup_max_age_bars: int = Field(60, ge=5, le=200)
    low_rr_action: Literal["wait", "warn", "cancel"] = "wait"

    def displacement(self) -> tuple[float, float]:
        """(leg_atr, body_mult) for the chosen sensitivity."""
        return {"low": (3.0, 1.6), "normal": (2.0, 1.2), "high": (1.5, 1.0)}.get(
            self.displacement_sensitivity, (self.disp_leg_atr, self.disp_body_mult))

    @model_validator(mode="after")
    def _zone(self):
        if not self.fib_equilibrium <= self.entry_fib <= self.fib_zone_top:
            raise ValueError("entry_fib must lie between fib_equilibrium and fib_zone_top")
        return self


class RiskCfg(_S):
    instrument: Literal["MNQ", "NQ"] = "MNQ"
    max_risk_per_trade: float = Field(200.0, gt=0)     # dollars, per account
    max_daily_loss: float = Field(400.0, gt=0)         # dollars, per account
    max_trades_per_day: int = Field(3, ge=1, le=50)
    max_contracts: int = Field(5, ge=1, le=500)        # per account
    accounts: int = Field(1, ge=1, le=100)
    min_rr: float = Field(1.5, ge=0, le=20)
    rr_target: Literal["tp2", "tp1"] = "tp2"           # which target the minimum applies to
    stop_mode: Literal["sweep", "structure"] = "sweep"
    stop_buffer: float = Field(2.0, ge=0, le=100)      # points
    max_tp2_extension: float = Field(1.0, ge=0, le=10) # TP2 at most this many legs past TP1
    commission_per_side: float = Field(0.75, ge=0)     # dollars per contract, for statistics


class NotifyCfg(_S):
    desktop: bool = True
    sound: bool = True
    discord: bool = False
    phone: bool = False                     # ntfy.sh push
    ntfy_server: str = "https://ntfy.sh"
    notify_developing: bool = True
    notify_armed: bool = True
    notify_entry: bool = True
    notify_invalidated: bool = True
    max_event_age_s: float = Field(3.0, ge=0.2, le=30)  # older signals are never sent

    @field_validator("ntfy_server")
    @classmethod
    def _https(cls, v):
        if not v.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            raise ValueError("ntfy server must use https")
        return v.rstrip("/")


class DataCfg(_S):
    provider: Literal["simulation", "replay", "databento", "ninjatrader"] = "simulation"
    symbol_override: str = ""               # e.g. MNQH7; blank = automatic front month
    stale_after_s: float = Field(5.0, ge=1, le=120)     # no tick for this long = stale
    max_latency_s: float = Field(2.0, ge=0.2, le=30)    # exchange-to-app delay = delayed
    bar_close_grace_ms: int = Field(250, ge=0, le=3000)
    save_ticks: bool = True
    ninjatrader_port: int = Field(8788, ge=1024, le=65535)
    sim_scenario: Literal["short", "long", "choppy", "mixed"] = "mixed"
    sim_speed: float = Field(10.0, ge=0.1, le=1000)
    replay_file: str = ""
    replay_speed: float = Field(10.0, ge=0.1, le=1000)


class AiCfg(_S):
    enabled: bool = False
    model: str = "claude-opus-5-6"
    max_calls_per_day: int = Field(20, ge=1, le=500)
    timeout_s: float = Field(45, ge=5, le=300)


class NewsCfg(_S):
    enabled: bool = True
    url: str = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    currencies: list[str] = ["USD"]
    impacts: list[str] = ["High"]
    warn_minutes: list[int] = [15, 5]


class ServerCfg(_S):
    port: int = Field(8787, ge=1024, le=65535)


class Settings(_S):
    session: SessionCfg = SessionCfg()
    strategy: StrategyCfg = StrategyCfg()
    risk: RiskCfg = RiskCfg()
    notify: NotifyCfg = NotifyCfg()
    data: DataCfg = DataCfg()
    ai: AiCfg = AiCfg()
    news: NewsCfg = NewsCfg()
    server: ServerCfg = ServerCfg()


def data_dir() -> Path:
    if env := os.environ.get("NQA_DATA_DIR"):
        p = Path(env)
    elif sys.platform == "win32":
        # Not AppData: Windows gives programs started by a packaged app a private copy of that.
        p = Path.home() / "NQAssistant" / "data"
    else:
        p = Path.home() / ".nq-assistant"
    p.mkdir(parents=True, exist_ok=True)
    return p


def atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_settings(path: Path | None = None) -> Settings:
    path = path or data_dir() / "settings.json"
    if not path.exists():
        return Settings()
    try:
        return Settings.model_validate_json(path.read_text(encoding="utf-8"))
    except ValueError:
        # Never run on half-understood settings silently: keep the bad file and start from defaults.
        path.replace(path.with_suffix(".invalid.json"))
        return Settings()


def save_settings(s: Settings, path: Path | None = None) -> None:
    atomic_write(path or data_dir() / "settings.json", json.dumps(s.model_dump(), indent=2))
