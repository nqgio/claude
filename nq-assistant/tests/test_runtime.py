"""The whole live path with a scripted feed: when may a notification leave the app?"""
import asyncio

import pytest
from conftest import CANDLE1, DAY, LEADIN, at, premarket, ticks

from nqa import runtime as rtm
from nqa.config import Settings
from nqa.providers import Provider
from nqa.runtime import Runtime
from nqa.store import Store

CANDLE2 = [27670, 27673, 27674, 27671]          # retest while candle 2 is still open


class Clock:
    t = 0.0


class Feed(Provider):
    """Stands in for a live provider. The test pushes trades and moves time."""
    run_kind = "LIVE"
    started: list = []

    def clock(self):
        return Clock.t

    async def run(self, sink, resume_from):
        self.sink = sink
        Feed.started.append(resume_from)
        if resume_from is None:
            sink.on_history(premarket())
        sink.on_connected("scripted")
        self.end = asyncio.get_running_loop().create_future()
        await self.end


@pytest.fixture
def live(monkeypatch):
    Feed.started = []
    Clock.t = at("09:29")
    monkeypatch.setattr(rtm, "now_utc", lambda: Clock.t)
    monkeypatch.setattr(rtm, "make_provider", lambda cfg, sym: Feed(cfg, sym))
    cfg = Settings()
    cfg.data.provider = "databento"
    cfg.news.enabled = cfg.notify.sound = cfg.notify.desktop = False
    return cfg


async def boot(cfg, store):
    rt = Runtime(cfg, store)
    rt.start()
    for _ in range(100):
        await asyncio.sleep(0.01)
        if rt.connected:
            return rt
    raise AssertionError(f"not connected: {rt.state} {rt.detail}")


async def play(rt, tks, late=0.0):
    for t in tks:
        Clock.t = max(Clock.t, t.ts + late)
        rt.provider.sink.on_ticks([t])
        while rt.queue:
            await asyncio.sleep(0)
    await asyncio.sleep(0)


def sent(store, status="sent", *, system=False, side="-S-"):
    """Stages in order for one side. The pullback also forms a small counter-trend long, which is
    a separate setup and not what these tests follow."""
    return [n["stage"] for n in reversed(store.notifications()) if n["status"].startswith(status)
            and (side in n["setup_id"] or system and n["stage"] in ("info", "error"))]


async def test_example_alerts_once_and_before_the_candle_closes(live):
    store = Store(":memory:")
    rt = await boot(live, store)
    await play(rt, ticks("09:30", [*LEADIN, CANDLE1]))
    await play(rt, ticks("09:35", [[27670]]))
    assert sent(store) == ["developing", "armed"], "a rejection alone must not alert an entry"
    await play(rt, ticks("09:35", [CANDLE2])[1:])
    assert sent(store) == ["developing", "armed", "entry"]
    n = next(n for n in store.notifications() if n["stage"] == "entry")
    assert at("09:35") < n["ts"] < at("09:36") and "POTENTIAL SHORT ENTRY" in n["title"]
    assert "Entry model: A" in n["body"] and "27,674" in n["body"]
    # Price wobbling around the level afterwards adds nothing.
    await play(rt, ticks("09:36", [[27672, 27675, 27671, 27676, 27670]]))
    assert sent(store) == ["developing", "armed", "entry"]
    assert rt.view()["setup"]["signal"]["model"] == "A"
    await rt.stop()


async def test_late_prices_never_produce_an_alert(live):
    store = Store(":memory:")
    rt = await boot(live, store)
    await play(rt, ticks("09:30", [*LEADIN, CANDLE1, CANDLE2]), late=8)
    assert sent(store) == []
    assert set(sent(store, "suppressed")) == {"developing", "armed", "entry"}
    assert all("market data" in n["status"] for n in store.notifications())
    await rt.stop()


async def test_stale_feed_cancels_the_setup_and_suspends_signals(live):
    store = Store(":memory:")
    rt = await boot(live, store)
    await play(rt, ticks("09:30", [*LEADIN, CANDLE1]) + ticks("09:35", [[27665]]))
    assert sent(store)[-1] == "armed"
    Clock.t += 7
    await asyncio.sleep(0.15)
    assert rt.state == "stale" and rt.view()["feed"]["state"] == "stale"
    assert sent(store, system=True)[-1] == "error" and "invalidated" in sent(store)
    # Prices resume, right at the retest level: no entry from the cancelled setup.
    await play(rt, ticks("09:35", [[27665, 27670, 27674, 27675]])[2:])
    assert rt.state == "live" and "entry" not in sent(store)
    assert sent(store, system=True)[-1] == "info"
    await rt.stop()


async def test_nothing_is_sent_outside_the_window(live):
    store = Store(":memory:")
    live.session.signal_start, live.session.signal_end = "09:40", "09:50"
    rt = await boot(live, store)
    await play(rt, ticks("09:30", [*LEADIN, CANDLE1, CANDLE2]))      # before
    await play(rt, ticks("09:50", [*LEADIN, CANDLE1, CANDLE2]))      # after
    assert sent(store) == [] and "entry" not in sent(store, "suppressed")
    await rt.stop()


async def test_restart_restores_the_setup_without_repeating_alerts(live, tmp_path):
    store = Store(tmp_path / "j.db")
    rt = await boot(live, store)
    rt.set_bias("Bearish")
    await play(rt, ticks("09:30", [*LEADIN, CANDLE1]) + ticks("09:35", [[27665]]))
    before = rt.view()["setup"]
    last = rt.last_tick_ts
    await rt.stop()

    rt = await boot(live, store)
    assert Feed.started == [None, last], "must continue after the last trade it recorded"
    after = rt.view()["setup"]
    assert after["state"] == "armed" and {k: after[k] for k in ("id", "fib", "rejection")} == \
        {k: before[k] for k in ("id", "fib", "rejection")}
    assert rt.engine.bias == "Bearish" and rt.engine.manual_bias == "Bearish"
    assert sent(store) == ["developing", "armed"]
    await play(rt, ticks("09:35", [[27665, 27668, 27671, 27674]])[1:])
    assert sent(store) == ["developing", "armed", "entry"]
    await rt.stop()


async def test_feed_reconnects_and_disconnects_after_the_session(live):
    store = Store(":memory:")
    rt = await boot(live, store)
    await play(rt, ticks("09:30", LEADIN))
    rt.provider.end.set_exception(ConnectionError("cable pulled"))
    await asyncio.sleep(0.05)
    assert rt.state == "disconnected" and "cable pulled" in rt.detail
    await asyncio.sleep(1.1)                        # first retry comes after one second
    assert len(Feed.started) == 2 and rt.connected
    await play(rt, ticks("10:59", [[27650, 27651]]))
    Clock.t = at("11:00") + 2
    await asyncio.sleep(0.15)
    assert store.sessions()[0]["date"] == str(DAY) and rt.summary["data_incidents"] >= 1
    Clock.t = at("12:06")
    await asyncio.sleep(0.2)
    assert rt.state == "off" and not rt.connected and rt.view()["summary"]["final"]
    assert rt.view()["phase"]["name"] == "after"
    await rt.stop()


async def test_unexpected_feed_errors_do_not_kill_the_app(live):
    rt = await boot(live, Store(":memory:"))
    rt.provider.end.set_exception(KeyError("odd message"))
    await asyncio.sleep(0.05)
    assert rt.fatal is None and rt.state == "disconnected"
    await rt.stop()


async def test_no_session_on_a_holiday(live):
    from datetime import date
    Clock.t = at("09:29", date(2027, 1, 1))
    rt = Runtime(live, Store(":memory:"))
    rt.start()
    await asyncio.sleep(0.1)
    v = rt.view()
    assert not rt.connected and v["phase"]["name"] == "closed" and v["phase"]["why"]
    assert v["phase"]["ends"] == at("09:00", date(2027, 1, 4))
    await rt.stop()


async def test_missing_feed_is_reported(live):
    store = Store(":memory:")
    rt = await boot(live, store)            # connected, but no trade ever arrives
    await asyncio.sleep(0.1)
    Clock.t += 61
    await asyncio.sleep(0.15)
    assert [n["title"] for n in store.notifications()] == ["MNQ | NOT RECEIVING PRICES"]
    await rt.stop()


@pytest.mark.parametrize("scenario", ["short", "long"])
async def test_simulation_reaches_an_entry(scenario, monkeypatch):
    from nqa.providers.simulation import SimulationProvider
    monkeypatch.setattr(rtm, "make_provider", lambda c, s: SimulationProvider(c, s, DAY, 3))
    cfg = Settings()
    cfg.notify.sound = cfg.notify.desktop = False
    cfg.data.sim_scenario, cfg.data.sim_speed = scenario, 1000
    store = Store(":memory:")
    rt = Runtime(cfg, store)
    rt.start()
    for _ in range(300):
        await asyncio.sleep(0.05)
        if rt.state == "finished":
            break
    assert "entry" in sent(store, side="-S-" if scenario == "short" else "-L-")
    assert rt.run_id.startswith("SIM-") and store.setups("LIVE") == [] and store.sessions("SIM")
    assert all(n["title"].startswith("[SIM] ") for n in store.notifications())
    assert any(s["direction"] == scenario and s["model"] for s in store.setups("SIM"))
    await rt.stop()
