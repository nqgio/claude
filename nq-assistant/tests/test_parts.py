"""Calendar, contracts, bars, levels and risk arithmetic."""
from datetime import date, datetime, timedelta, timezone

import pytest
from conftest import DAY, at, premarket
from nqa.bars import BAR, Bar, BarBuilder, Tick
from nqa.config import RiskCfg, Settings, load_settings, save_settings
from nqa.contracts import SPECS, display_symbol, raw_symbol
from nqa.levels import LevelBook
from nqa.risk import DayState, TradeSim, build_plan
from nqa.timeutil import closed_reason, et_ts, next_session_date, trade_date, us_market_holidays, \
    window_ts


def utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%H:%M")


def test_open_follows_daylight_saving():
    assert utc(et_ts(date(2027, 3, 12), "09:30")) == "14:30"    # Friday before the change
    assert utc(et_ts(date(2027, 3, 15), "09:30")) == "13:30"    # Monday after it
    assert utc(et_ts(date(2027, 11, 5), "09:30")) == "13:30"
    assert utc(et_ts(date(2027, 11, 8), "09:30")) == "14:30"


def test_holidays_2027():
    # NYSE full closures worked out by hand for 2027 (two fall on the observed Friday).
    assert sorted(us_market_holidays(2027)) == [date(2027, *x) for x in (
        (1, 1), (1, 18), (2, 15), (3, 26), (5, 31), (6, 18), (7, 5), (9, 6), (11, 25), (12, 24))]
    assert closed_reason(date(2027, 1, 2)) == "Weekend"
    assert next_session_date(date(2027, 1, 1)) == date(2027, 1, 4)
    assert closed_reason(date(2027, 1, 5), ["2027-01-05"]) == "Closed (your settings)"
    assert date(2021, 12, 31) not in us_market_holidays(2021)   # Saturday New Year is not moved


def test_trade_date_rolls_at_six_pm():
    assert trade_date(et_ts(date(2026, 12, 29), "17:59")) == date(2026, 12, 29)
    assert trade_date(et_ts(date(2026, 12, 29), "18:00")) == date(2026, 12, 30)
    a, b = window_ts(DAY, "20:00", "00:00")
    assert (a, b) == (et_ts(date(2026, 12, 29), "20:00"), et_ts(DAY, "00:00"))


def test_front_month():
    assert display_symbol("MNQ", date(2026, 12, 31)) == "MNQH2027"     # matches the user's example
    assert raw_symbol("NQ", date(2026, 12, 11)) == "NQZ6"
    assert raw_symbol("NQ", date(2026, 12, 14)) == "NQH7"              # Monday of expiry week
    assert (SPECS["NQ"].tick_value, SPECS["MNQ"].tick_value) == (5.0, 0.5)


def test_bars_never_change_after_closing():
    b, t0 = BarBuilder(), et_ts(DAY, "10:00")
    b.on_tick(Tick(t0 + 1, 100))
    assert b.on_clock(t0 + 59.9) is None
    bar = b.on_clock(t0 + 60)
    assert (bar.o, bar.c, bar.ts) == (100, 100, t0)
    assert b.on_tick(Tick(t0 + 59.99, 90)) == (None, False) and b.late_ticks == 1
    assert bar.l == 100


def test_session_levels_and_previous_day():
    bars = []
    for back, base in ((1, 100.0), (0, 200.0)):
        d = DAY - timedelta(days=back)
        start = int(et_ts(d - timedelta(days=1), "18:00"))
        for i in range(23 * 60 if back else 15 * 60 + 30):
            hhmm = i // 60 + 18
            px = base + (hhmm % 24) / 10
            bars.append(Bar(start + i * BAR, px, px + .25, px - .25, px))
    book = LevelBook(Settings().session, Settings().strategy)
    for b in bars:
        book.on_bar(b)
    got = {(l.kind, l.side): l.price for l in book.levels.values() if l.kind != "swing"}
    assert got[("prev_day", "high")] == 102.55 and got[("prev_day", "low")] == 99.75
    assert got[("asia", "high")] == 202.55 and got[("asia", "low")] == 201.75
    assert got[("london", "high")] == 200.65 and got[("london", "low")] == 199.95
    assert got[("premarket", "high")] == 201.15 and got[("premarket", "low")] == 200.15


def test_levels_are_not_usable_before_their_session_ends():
    book = LevelBook(Settings().session, Settings().strategy)
    for b in premarket():
        if b.ts >= at("09:29"):
            break
        book.on_bar(b)
    assert not [l for l in book.levels.values() if l.kind == "premarket"]
    assert {d["kind"] for d in book.provisional()} == {"premarket"}


def test_equal_highs_need_two_matching_untouched_swings():
    def highs(second):
        book = LevelBook(Settings().session, Settings().strategy)
        t0 = int(at("06:00"))
        for i in range(40):
            h = 110 if i == 10 else second if i == 25 else 100 + (i % 2)
            book.on_bar(Bar(t0 + i * BAR, 99, h, 98 - (i % 2), 99))
        return [(l.kind, l.price) for l in book.levels.values()
                if l.side == "high" and l.price > 105]
    assert highs(109) == [("equal", 110)]
    assert sorted(highs(106)) == [("swing", 106), ("swing", 110)]


# -------------------------------------------------------------------------------------- risk
def plan(cfg=None, day=None, entry=27674, stop=27722, tp1=27628, tp2=27560, d="short"):
    return build_plan(d, entry, stop, tp1, "TP1", tp2, "TP2", cfg or RiskCfg(), day or DayState())


def test_dollar_math_for_both_contracts():
    p = plan(RiskCfg(instrument="MNQ", max_risk_per_trade=200, accounts=3))
    assert (p.risk_pts, p.reward1_pts, p.reward2_pts) == (48, 46, 114)
    assert p.one_lot_risk_usd == 96 and p.contracts == 2          # 200/96 = 2.08, floored
    assert (p.risk_usd, p.total_risk_usd, p.reward2_usd) == (192, 576, 456)
    assert p.rr == pytest.approx(114 / 48)
    p = plan(RiskCfg(instrument="NQ", max_risk_per_trade=960, max_daily_loss=5000))
    assert p.contracts == 1 and p.risk_usd == 960                 # exactly at the limit is allowed
    p = plan(RiskCfg(instrument="NQ", max_risk_per_trade=959.99, max_daily_loss=5000))
    assert p.contracts == 0 and p.no_trade.startswith("One NQ risks $960.00")


def test_contract_count_never_exceeds_risk():
    for r in range(50, 2000, 37):
        p = plan(RiskCfg(max_risk_per_trade=r, max_daily_loss=1e6, max_contracts=500))
        assert p.contracts * p.one_lot_risk_usd <= r < (p.contracts + 1) * p.one_lot_risk_usd


def test_daily_limits():
    cfg = RiskCfg(max_risk_per_trade=200, max_daily_loss=300, max_trades_per_day=2)
    assert plan(cfg, DayState(1, -150)).contracts == 1            # only $150 left today
    assert plan(cfg, DayState(1, -250)).no_trade                  # $50 left, one lot is $96
    assert "loss limit" in plan(cfg, DayState(1, -300)).no_trade
    assert "2 trades" in plan(cfg, DayState(2, 500)).no_trade
    assert plan(cfg, DayState(1, 900)).contracts == 2             # profit does not raise risk


def test_stop_rounds_away_from_price():
    assert plan(stop=27722.1).stop == 27722.25
    assert plan(entry=27628, stop=27579.9, tp1=27674, tp2=None, d="long").stop == 27579.75


def test_sim_fills_are_conservative():
    p = plan()
    s = TradeSim(p, 0, slip=0.5)
    assert s.entry == 27673.5                     # sold half a point worse
    s.on_tick(27560, 1)
    assert not s.done                             # touching the target is not a fill
    s.on_tick(27559.75, 2)
    assert (s.outcome, s.exit) == ("target", 27560)
    s = TradeSim(p, 0, slip=0.5)
    s.on_tick(27730, 1)                           # gapped through the stop
    assert (s.outcome, s.exit) == ("stop", 27730.5)
    s = TradeSim(p, 0, delay_s=3)
    s.on_tick(27670, 1)
    assert s.entry is None
    s.on_tick(27668, 3.5)
    assert s.entry == 27668                       # reaction time costs you the move
    s = TradeSim(p, 0, delay_s=3)
    s.on_tick(27559, 2)
    assert s.outcome == "missed"


def test_settings_round_trip_and_corruption(tmp_path):
    s, f = Settings(), tmp_path / "s.json"
    s.risk.max_risk_per_trade = 123
    save_settings(s, f)
    assert load_settings(f).risk.max_risk_per_trade == 123
    f.write_text("{broken")
    assert load_settings(f) == Settings() and (tmp_path / "s.invalid.json").exists()
    with pytest.raises(ValueError):
        s.session.signal_end = "09:00"
