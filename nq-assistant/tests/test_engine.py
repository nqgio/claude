import random
from datetime import date

import pytest
from conftest import CANDLE1, DAY, LEADIN, Rig, at, premarket, ticks
from nqa.bars import Bar, Tick
from nqa.config import Settings
from nqa.engine import Engine
from nqa.timeutil import et_ts


def walk(seed, start="09:30", minutes=100, d=DAY, step=1.6, px=27670.0):
    """A volatile random session, ~40 trades a minute."""
    rnd, out, drift = random.Random(seed), [], 0.0
    t0 = et_ts(d, start)
    for i in range(minutes * 40):
        if i % 160 == 0:
            drift = rnd.gauss(0, 0.35)
        px += round((rnd.gauss(drift, step)) * 4) / 4
        out.append(Tick(t0 + i * 1.5, px, rnd.randint(1, 5)))
    return out


def mirror_cfg():
    c = Settings()
    c.risk.min_rr = 0.5
    return c


def run(bars, tks, cfg):
    ev = []
    e = Engine(cfg, ev.append)
    e.warmup(bars)
    for t in tks:
        e.on_tick(t)
    e.on_clock(tks[-1].ts + 60)
    return ev


def key(ev, flip=None):
    out = []
    for e in ev:
        d = e.data
        side = d.get("direction")
        nums = [d.get(k) for k in ("sweep_price", "disp_price", "price")]
        if flip:
            side = {"short": "long", "long": "short", None: None}[side]
            nums = [None if n is None else flip - n for n in nums]
        if e.kind != "bias":
            out.append((e.kind, e.ts, side, d.get("model"), *nums))
    return sorted(out, key=str)


@pytest.mark.parametrize("seed", range(60))
def test_long_and_short_are_exact_mirrors(seed):
    k = 2 * 27670.0
    bars, tks = premarket(), walk(seed)
    a = run(bars, tks, mirror_cfg())
    b = run([Bar(x.ts, k - x.o, k - x.l, k - x.h, k - x.c, x.v) for x in bars],
            [Tick(t.ts, k - t.price, t.size) for t in tks], mirror_cfg())
    assert key(a) == key(b, flip=k)


def test_random_sessions_do_produce_signals():
    """Guards the property tests above and below against passing on empty output."""
    kinds = [e.kind for s in range(60) for e in run(premarket(), walk(s), mirror_cfg())]
    assert kinds.count("entry") >= 10 and kinds.count("invalidated") >= 10


@pytest.mark.parametrize("seed", range(12))
def test_no_lookahead_or_repainting(seed):
    """Cutting the data anywhere must leave every earlier event exactly as it was."""
    bars, tks = premarket(), walk(seed)
    full = [(e.kind, e.ts, e.data.get("id"), e.data.get("price"), e.data.get("sweep_price"),
             e.data.get("disp_price")) for e in run(bars, tks, mirror_cfg())]
    for cut in (900, 1777, 2600, 3333):
        ev = []
        e = Engine(mirror_cfg(), ev.append)
        e.warmup(bars)
        for t in tks[:cut]:
            e.on_tick(t)
        part = [(x.kind, x.ts, x.data.get("id"), x.data.get("price"), x.data.get("sweep_price"),
                 x.data.get("disp_price")) for x in ev]
        assert part == full[:len(part)]


@pytest.mark.parametrize("seed", range(60))
def test_rules_hold_on_random_sessions(seed):
    ev = run(premarket(), walk(seed), mirror_cfg())
    entries = [e for e in ev if e.kind == "entry"]
    assert len({e.data["id"] for e in entries}) == len(entries)      # never twice per setup
    for e in entries:
        d, s = e.data, 1 if e.data["direction"] == "short" else -1
        assert at("09:30") <= e.ts < at("11:00")
        assert d["armed_ts"] <= e.ts and d["touched_ts"] < d["armed_ts"]
        assert d["sweep_ts"] < d["disp_ts"] <= d["armed_ts"]
        close = d["rejection"][4]
        assert s * close < s * d["equilibrium"]                       # closed back outside
        n = int(e.ts // 60) - d["rejection"][0] // 60
        assert 1 <= n <= 5 and (d["model"] != "A" or n >= 1)
        lo, hi = sorted(d["zone"])
        if d["model"] in "AB":
            assert lo <= d["price"] <= hi
        else:
            assert s * d["price"] < s * d["equilibrium"]


# ---------------------------------------------------------------- invalidation, one rule at a time
def armed(cfg=None):
    r = Rig(cfg).play("09:30", LEADIN).play("09:34", [CANDLE1])
    r.e.on_clock(at("09:35"))
    assert r.kinds("armed") == ["armed"]
    return r


def short_end(r):
    return [e.data["reason"] for e in r.events
            if e.kind == "invalidated" and e.data["direction"] == "short"]


def test_breaking_the_sweep_extreme_cancels():
    cfg = Settings()
    cfg.strategy.model_a = cfg.strategy.model_b = cfg.strategy.model_c = False
    r = armed(cfg).play("09:35", [[27670, 27700, 27720]])
    assert short_end(r) == []
    r.feed([Tick(at("09:35") + 50, 27720.25)])
    assert short_end(r) == ["Price broke the original sweep high"]


def test_close_beyond_0705_cancels_before_and_after_arming():
    r = Rig().play("09:30", LEADIN).play("09:34", [[27660, 27680, 27693]])
    r.e.on_clock(at("09:35"))
    assert short_end(r) == ["Price closed beyond 0.705"]
    cfg = Settings()
    cfg.strategy.model_a = cfg.strategy.model_b = False     # keep it armed
    r = armed(cfg).play("09:35", [[27670, 27680, 27695]])
    assert short_end(r) == []                               # intrabar excursion is allowed
    r.e.on_clock(at("09:36"))
    assert short_end(r) == ["Price closed beyond 0.705"]


def test_target_before_entry_cancels():
    r = armed().play("09:35", [[27668, 27650, 27628.25]])
    assert short_end(r) == []
    r.feed([Tick(at("09:35") + 55, 27628)])
    assert short_end(r) == ["Target reached before an entry"]
    r.play("09:36", [[27650, 27674, 27680]])                # do not chase
    assert r.kinds("entry") == []


def test_retest_expires_after_five_candles():
    drift = [[27660, 27655, 27660]] * 5
    r = armed().play("09:35", drift)
    assert short_end(r) == []
    r.e.on_clock(at("09:40"))
    assert short_end(r) == ["No retest within 5 candles"]
    r = armed().play("09:35", drift[:4]).play("09:39", [[27660, 27674]])   # candle 5 still counts
    assert r.one("entry").data["model"] == "B"


def test_closing_inside_the_zone_then_below_confirms():
    r = Rig().play("09:30", LEADIN).play("09:34", [[27660, 27675, 27680], [27680, 27682, 27671]])
    assert r.kinds("armed") == []
    r.e.on_clock(at("09:36"))
    assert r.one("armed").ts == at("09:36")


def test_bullish_candle_can_reject():
    r = Rig().play("09:30", LEADIN).play("09:34", [[27650, 27676, 27673]])
    r.e.on_clock(at("09:35"))
    o, h, l, c = r.one("armed").data["rejection"][1:5]
    assert c > o


def test_new_low_before_arming_moves_the_fib_and_needs_a_new_touch():
    # Touches equilibrium of the old leg, then extends to a new low inside the same candle.
    r = Rig().play("09:30", LEADIN).play("09:34", [[27660, 27676, 27650, 27600, 27610]])
    r.e.on_clock(at("09:35"))
    assert r.kinds("armed") == []
    st = r.e.setups["short"]
    assert st.p(st.low) == 27600 and st.p(st.fib(0.5)) == 27660


def test_anchors_freeze_once_armed():
    r = armed()
    before = r.one("armed").data["fib"]
    r.play("09:35", [[27668, 27640, 27674]])
    assert r.one("entry").data["fib"] == before


def test_model_priority_and_no_duplicate_alert():
    r = armed().play("09:35", [[27670, 27676, 27672, 27676, 27672]])
    assert r.kinds("entry") == ["entry"]
    trig = r.e.history[0].triggers
    assert set(trig) == {"A", "C"} and trig["A"].notified and not trig["C"].notified
    r.play("09:36", [[27672, 27675, 27671]])
    assert r.kinds("entry") == ["entry"]


def test_disabled_models_never_alert():
    for off, want in (("ab", "C"), ("ac", "B"), ("bc", "A")):
        cfg = Settings()
        for m in off:
            setattr(cfg.strategy, f"model_{m}", False)
        r = armed(cfg).play("09:35", [[27670, 27676, 27670], [27668, 27676, 27670]])
        assert r.one("entry").data["model"] == want


def test_manual_bias_blocks_and_cancels():
    r = armed()
    r.e.set_manual_bias("Bullish")
    assert short_end(r) == ["Directional bias is Bullish, against this short"]
    r = armed()
    r.e.set_manual_bias("Neutral")
    assert short_end(r) == []


def test_data_gap_cancels_everything():
    r = armed()
    r.e.data_gap(at("09:35") + 5)
    assert short_end(r) == ["Market data was delayed or disconnected"]
    r.play("09:35", [[27670, 27676]])
    assert r.kinds("entry") == []


# ---------------------------------------------------------------- trading window
@pytest.mark.parametrize("start,fires", [("09:20", False), ("09:29", False), ("10:50", True),
                                         ("10:55", False), ("11:00", False), ("13:00", False)])
def test_nothing_fires_outside_the_window(start, fires):
    """The same pattern, shifted. From 10:55 the retest lands at 11:00, one second too late."""
    r = Rig()
    r.events.clear()
    r.play(start, [*LEADIN, CANDLE1, [27670, 27676]])
    r.e.on_clock(at("14:00"))
    assert bool(r.kinds("entry")) is fires
    for e in r.events:
        if e.kind in ("developing", "armed", "entry", "sweep"):
            assert at("09:30") <= e.ts <= at("11:00")


def test_session_end_cancels_an_armed_setup():
    r = Rig().play("10:54", [*LEADIN, CANDLE1])
    r.e.on_clock(at("10:59"))
    r.play("10:59", [[27670, 27660]])
    r.e.on_clock(at("11:00"))
    assert short_end(r) == ["Trading session ended"]


def test_holiday_and_weekend_never_signal():
    new_year = date(2027, 1, 1)
    ev = []
    e = Engine(Settings(), ev.append)
    e.warmup(premarket(new_year))
    for t in ticks("09:30", [*LEADIN, CANDLE1, [27670, 27676]], d=new_year):
        e.on_tick(t)
    assert e.closed == "New Year's Day"
    assert not [x for x in ev if x.kind in ("developing", "armed", "entry")]


def test_simulated_outcome_target_and_stop():
    r = armed().play("09:35", [[27670, 27674, 27660], [27640, 27600, 27561, 27560, 27559.75]])
    out = r.one("outcome").data["signal"]["sim"]
    assert (out["outcome"], out["points"], out["tp1_hit"]) == ("target", 114, True)
    r = armed().play("09:35", [[27670, 27674, 27690], [27715, 27722]])
    out = r.one("outcome").data["signal"]["sim"]
    assert (out["outcome"], out["points"]) == ("stop", -48)
    assert out["mae"] == 48
