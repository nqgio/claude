from datetime import date, timedelta

import pytest
from conftest import CANDLE1, DAY, LEADIN, Rig, at, premarket, ticks

from nqa.backtest import data
from nqa.backtest.cli import make_synthetic
from nqa.backtest.metrics import interval, stats, summarise, verdict
from nqa.backtest.report import build, save, to_text, walk_forward
from nqa.backtest.run import Costs, DayResult, Trade, run_day
from nqa.bars import Bar, Tick
from nqa.config import Settings, data_dir

FREE = Costs(slip_points=0, delay_s=0)
AFTER = [[27670, 27673, 27674, 27671], [27671, 27660, 27645, 27630], [27630, 27620, 27600, 27590],
         [27590, 27570, 27555, 27550]]


def day(extra=AFTER):
    return data.Day(DAY, premarket(), ticks("09:30", [*LEADIN, CANDLE1, *extra]))


def shorts(r):
    return [t for t in r.trades if t.direction == "short"]


def test_example_day_with_ticks():
    t, = shorts(run_day(Settings(), day(), FREE))
    assert (t.model, t.signal, t.entry, t.stop, t.target) == ("A", 27674, 27674, 27722, 27560)
    assert t.outcome == "target" and t.points == 114 and t.r == pytest.approx(114 / 48)
    assert t.net == pytest.approx(114 * 2 - 1.5) and t.tp1_hit and not t.ambiguous


def test_costs_and_reaction_time_make_the_result_worse():
    t, = shorts(run_day(Settings(), day(), Costs(slip_points=1, delay_s=20)))
    assert t.entry < 27674, "a late short fill in a falling market is lower"
    assert t.points < 114


def test_signals_match_the_live_engine():
    d = day()
    live = Rig()
    live.feed(d.ticks)
    want = [(e.data["id"], e.ts, e.data["price"]) for e in live.events if e.kind == "entry"]
    got = [(t.setup, t.ts, t.signal) for t in run_day(Settings(), d, FREE).trades]
    assert got == want


def to_bars(tks):
    out = {}
    for t in tks:
        b = out.setdefault(int(t.ts // 60 * 60), Bar(int(t.ts // 60 * 60), t.price, t.price,
                                                     t.price, t.price, 0))
        b.h, b.l, b.c, b.v = max(b.h, t.price), min(b.l, t.price), t.price, b.v + 1
    return list(out.values())


def test_bars_that_could_hit_stop_or_target_are_flagged_and_scored_as_the_loss():
    d = day([[27670, 27674, 27671], [27671, 27730, 27550, 27600]])
    d = data.Day(DAY, d.context, bars=to_bars(d.ticks))
    t, = shorts(run_day(Settings(), d, FREE))
    assert t.ambiguous and t.outcome == "stop" and t.points < 0
    s = summarise([DayResult(str(DAY), "bars", [t])])
    assert s["trades"] == 0 and s["ambiguous"] == 1 and s["ambiguous_worst_net"] < 0


def test_bar_paths_visit_every_extreme():
    b = Bar(int(at("09:30")), 100, 103, 98, 101, 5)
    for hf in (True, False):
        px = [t.price for t in data.bar_path(b, hf)]
        assert px[0] == 100 and px[-1] == 101 and max(px) == 103 and min(px) == 98
        assert (px.index(103) < px.index(98)) == hf


def tr(net, r=None, d="2026-01-02", amb=False):
    return Trade(d, "x", "short", "A", 0, "09:45:00", 0, 0, 0, 0, 0, "target", 1, net / 2,
                 net / 100 if r is None else r, net, 0, 0, 5, False, amb)


def test_statistics():
    s = stats([tr(100), tr(-50), tr(-50), tr(200), tr(-100)])
    assert s["win_rate"] == 0.4 and s["profit_factor"] == 1.5 and s["net"] == 100
    assert s["max_drawdown"] == 100 and s["max_losing_streak"] == 2 and s["avg_win"] == 150
    assert stats([]) == {"trades": 0} and stats([tr(5)])["profit_factor"] is None
    lo, hi = interval([10.0] * 20 + [-10.0] * 20)
    assert lo < 0 < hi
    assert "too few" in verdict(stats([tr(100)] * 29))
    assert "Positive" in verdict(stats([tr(100), tr(50)] * 20))
    assert "Losing" in verdict(stats([tr(-100), tr(-50)] * 20))


def test_walk_forward_never_sees_the_future():
    """Settings X win early and lose later; Y the reverse. An honest test is caught out by this."""
    days = [str(date(2026, 1, 1) + timedelta(days=i)) for i in range(60)]
    x = [DayResult(d, "ticks", [tr(100 if i < 30 else -100, d=d)] * 3) for i, d in enumerate(days)]
    y = [DayResult(d, "ticks", [tr(-100 if i < 30 else 100, d=d)] * 3) for i, d in enumerate(days)]
    w = walk_forward(["x", "y"], [x, y], y)
    assert w["folds"][0]["chosen"] == "x" and all(f["train_end"] < f["test_from"] for f in w["folds"])
    assert w["folds"][2]["chosen"] == "x" and w["folds"][2]["test_expectancy_r"] == -1
    assert "too few" in walk_forward(["x"], [x[:8]], x[:8])["error"]


def test_report_on_synthetic_data_is_labelled():
    base = data_dir() / "synthetic"
    make_synthetic("MNQ", 6, base)
    days = [x for x in data.available("MNQ", base) if x[1] == "ticks"]
    assert len(days) == 6
    rep = build(Settings(), days, "MNQ", Costs(), synthetic=True, base=base, workers=1, quick=True)
    text = to_text(rep)
    assert rep["tick_sessions"] == 6 and "SYNTHETIC DATA" in text and "Your settings" in text
    p = save(rep)
    assert "synthetic" in p.name and p.with_suffix(".md").exists()


def test_tradingview_csv_import():
    f = data_dir() / "x.csv"
    rows = [f"{int(at('09:30')) + 60 * i},27700,27710,27690,{27700 + i},10" for i in range(90)]
    f.write_text("time,open,high,low,close,Volume\n" + "\n".join(rows))
    assert data.import_bars_csv(f, "NQ") == 90
    assert data.available("NQ") == [(DAY, "bars")]
    assert len(data.load_day("NQ", DAY).bars) == 90
    f.write_text("time,open,high,low,close\n" + "\n".join(
        f"{int(at('09:30')) + 300 * i},1,1,1,1" for i in range(9)))
    with pytest.raises(ValueError, match="1-minute"):
        data.import_bars_csv(f, "NQ")


def test_databento_requests_skip_closed_days_and_follow_the_roll():
    plan = data.databento_plan("MNQ", date(2026, 12, 10), date(2026, 12, 28))
    days = {r["day"]: r["symbol"] for r in plan if r["schema"] == "trades"}
    assert date(2026, 12, 25) not in days and date(2026, 12, 12) not in days
    assert days[date(2026, 12, 11)] == "MNQZ6" and days[date(2026, 12, 14)] == "MNQH7"
    assert {r["symbol"] for r in plan if r["schema"] == "ohlcv-1m"} == {"MNQZ6", "MNQH7"}


def test_thinning_keeps_every_traded_price():
    a = [Tick(at("09:30") + i * .1, p, 1) for i, p in enumerate([1, 1, 2, 2, 1, 1, 1, 3])]
    assert [t.price for t in data.thin(a)] == [1, 2, 1, 3]
