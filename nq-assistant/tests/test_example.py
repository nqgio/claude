"""Section 8 of the specification: the mandatory example, end to end from raw trades."""
import pytest
from conftest import CANDLE1, LEADIN, Rig, at, ticks
from nqa.config import Settings


def armed_rig(cfg=None):
    r = Rig(cfg).play("09:30", LEADIN).play("09:34", [CANDLE1])
    r.e.on_clock(at("09:35"))          # candle 1 closes at 27,670
    return r


def test_fibonacci_matches_the_example():
    s = armed_rig().one("armed").data
    assert s["direction"] == "short"
    assert s["sweep_price"] == 27720 and s["disp_price"] == 27628
    fib = {round(r, 4): p for r, p in s["fib"]}
    assert fib[0.5] == 27674
    assert fib[0.705] == pytest.approx(27692.86)
    assert fib[0.6025] == pytest.approx(27683.43)
    assert fib[0.79] == pytest.approx(27700.68)
    assert fib[1.0] == 27720 and fib[0.0] == 27628


def test_candle_1_confirms_rejection_but_gives_no_entry():
    r = armed_rig()
    short = [e.kind for e in r.events if e.data.get("direction") == "short"
             and e.kind in ("developing", "armed", "entry")]
    assert short == ["developing", "armed"] and r.kinds("entry") == []
    o, h, l, c = r.one("armed").data["rejection"][1:5]
    assert (o, h, c) == (27660, 27685, 27670)


def test_rejection_is_not_confirmed_before_candle_1_closes():
    r = Rig().play("09:30", LEADIN).play("09:34", [CANDLE1])
    assert r.kinds("armed", "entry") == []


def test_model_a_alerts_on_the_touch_before_candle_2_closes():
    r = armed_rig().feed(ticks("09:35", [[27670, 27671, 27673, 27673.75]]))
    assert r.kinds("entry") == []                       # one tick short of equilibrium
    r = armed_rig().feed(ticks("09:35", [[27670, 27671, 27673, 27673.75, 27674, 27676]]))
    e = r.one("entry")
    assert e.data["model"] == "A"
    assert e.data["price"] == 27674
    assert at("09:35") < e.ts < at("09:36")             # candle 2 was still forming
    assert r.e.builder.cur.ts == at("09:35")
    plan = e.data["signal"]["plan"]
    assert plan["stop"] == 27722 and plan["tp1"] == 27628
    assert plan["rr1"] == pytest.approx(46 / 48)


def test_no_model_a_when_candle_2_drops_away():
    r = armed_rig().play("09:35", [[27670, 27665, 27655, 27645]])
    r.e.on_clock(at("09:36"))
    assert r.kinds("entry", "invalidated") == []        # model B is still waiting
    assert r.e.setups["short"].state == "armed"
    r.play("09:36", [[27650, 27660, 27674]])
    assert r.one("entry").data["model"] == "B"


def test_model_c_waits_for_the_cross_back_below_equilibrium():
    cfg = Settings()
    cfg.strategy.model_a = cfg.strategy.model_b = False
    r = armed_rig(cfg).feed(ticks("09:35", [[27670, 27674, 27680, 27675, 27674]]))
    assert r.kinds("entry") == []                       # inside the zone is not enough
    r.feed([ticks("09:35", [[0, 0, 0, 0, 0, 27673.75]])[-1]])
    e = r.one("entry")
    assert e.data["model"] == "C" and e.data["price"] == 27673.75
    assert e.ts < at("09:36")


def test_literal_example_without_further_liquidity():
    """With no sell-side liquidity below 27,628 the trade offers only 1:0.96 at equilibrium, so the
    1:1.5 minimum holds the entry until price is deep enough in the zone to earn it."""
    cfg = Settings()
    cfg.risk.rr_target = "tp1"
    r = armed_rig(cfg).feed(ticks("09:35", [[27670, 27674, 27676]]))
    assert r.kinds("entry") == [] and r.kinds("rr_wait") == ["rr_wait"]
    r.feed(ticks("09:36", [[27680, 27684, 27684.5, 27685]]))
    e = r.one("entry")
    assert e.data["price"] == 27684.5
    assert e.data["signal"]["plan"]["rr1"] >= 1.5

    cfg.strategy.low_rr_action = "warn"                 # alert at the touch, flagged
    r = armed_rig(cfg).feed(ticks("09:35", [[27670, 27674]]))
    assert r.one("entry").data["signal"]["plan"]["rr_ok"] is False
