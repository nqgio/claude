import asyncio
import json
import types

import databento as db
import pytest
from conftest import DAY, at, premarket

from nqa import secrets
from nqa.bars import Tick
from nqa.config import Settings, data_dir
from nqa.providers import base, databento_live, make_provider, ninjatrader
from nqa.providers.base import ProviderError
from nqa.tickfile import TickRecorder, read_ticks, write_bars


class Sink:
    def __init__(self):
        self.bars, self.ticks, self.said, self.beats = None, [], [], 0

    def on_history(self, bars): self.bars = bars
    def on_ticks(self, t): self.ticks += t
    def on_connected(self, d): self.said.append(d)
    def on_heartbeat(self): self.beats += 1
    def on_gap(self, d): self.said.append("gap " + d)


async def until(f, n=200):
    for _ in range(n):
        if f():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


# ------------------------------------------------------------------ recording and replay
def test_recorder_keeps_exact_prices(tmp_path):
    r = TickRecorder(tmp_path, "NQ")
    want = [Tick(at("09:30") + i, 27836.25 + i / 4, 1 + i) for i in range(9)]
    r.write(DAY, want, 0)
    r.close()
    assert [(t.ts, t.price, t.size) for t in read_ticks(r.path(DAY))] == \
        [(t.ts, t.price, t.size) for t in want]
    r.path(DAY).open("a").write("17991,27")          # a line cut off by a crash
    r.compress_old(DAY.replace(day=31))
    assert not r.path(DAY).exists()
    assert len(list(read_ticks(tmp_path / f"{DAY}_NQ.csv.gz"))) == 10


def test_replay_needs_a_file():
    cfg = Settings()
    cfg.data.provider, cfg.data.replay_file = "replay", "nothing.csv"
    with pytest.raises(ProviderError, match="not found"):
        make_provider(cfg, "MNQH7")


async def test_replay_streams_the_recorded_day():
    cfg = Settings()
    cfg.data.provider, cfg.data.replay_speed = "replay", 1000
    r = TickRecorder(data_dir() / "ticks", "MNQ")
    r.write(DAY, [Tick(at("09:30") + i, 27700 + i, 1) for i in range(50)], 0)
    r.close()
    write_bars(data_dir() / "bars" / f"{DAY}_MNQ.csv", premarket())
    cfg.data.replay_file = f"{DAY}_MNQ.csv"
    p, s = make_provider(cfg, "MNQH7"), Sink()
    assert p.run_kind == "REPLAY"
    await p.run(s, None)
    assert len(s.ticks) == 50 and len(s.bars) == len(premarket())


# ------------------------------------------------------------------ history / trades hand-over
def test_mid_session_start_rebuilds_the_session_from_trades(monkeypatch):
    monkeypatch.setattr(base, "now_utc", lambda: at("10:12"))
    bars = premarket() + [b for b in premarket()[-1:]]
    kept, start = base.split_history(Settings(), bars, at("08:00"))
    assert kept[-1].ts == at("09:29") and start == pytest.approx(at("09:30"), abs=1e-3)
    # Trades reach back only to 09:41:30, so tracking starts on the next full minute.
    _, start = base.split_history(Settings(), bars, at("09:41") + 30)
    assert start == pytest.approx(at("09:42"), abs=1e-3)


# ------------------------------------------------------------------ NinjaTrader bridge
class Bridge:
    """Speaks the same protocol as the NinjaScript indicator."""

    def __init__(self, port):
        self.port = port

    async def open(self, inst="MNQ 03-27"):
        for _ in range(100):
            try:
                self.r, self.w = await asyncio.open_connection("127.0.0.1", self.port)
                break
            except OSError:
                await asyncio.sleep(0.01)
        self.send(t="hello", instrument=inst)
        return self

    def send(self, **m):
        self.w.write(json.dumps(m).encode() + b"\n")


@pytest.fixture
def nt(unused_tcp_port, monkeypatch):
    monkeypatch.setattr(base, "now_utc", lambda: at("09:20"))
    cfg = Settings()
    cfg.data.provider, cfg.data.ninjatrader_port = "ninjatrader", unused_tcp_port
    return make_provider(cfg, "MNQH7"), Bridge(unused_tcp_port), Sink()


async def test_ninjatrader_handshake_and_trades(nt):
    p, b, s = nt
    run = asyncio.create_task(p.run(s, None))
    await b.open()
    for x in premarket()[-20:-10]:
        b.send(t="bar", ts=x.ts, o=x.o, h=x.h, l=x.l, c=x.c, v=x.v)
    b.send(t="bars_done", ticks_from=at("09:00"))
    ask = json.loads(await asyncio.wait_for(b.r.readline(), 2))
    assert ask["t"] == "resume" and ask["after"] == pytest.approx(at("09:20"), abs=1e-3)
    assert len(s.bars) == 10
    b.w.write(b'{"t":"tick","ts":%f,"p":27700.25,"s":2}\n{"t":"ti' % at("09:20"))   # split line
    await b.w.drain()
    await until(lambda: s.ticks)
    b.w.write(b'ck","ts":%f,"p":27700.5,"s":1}\n{"t":"hb"}\n' % (at("09:20") + 1))
    await until(lambda: s.beats)
    assert [t.price for t in s.ticks] == [27700.25, 27700.5]
    b.w.close()
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(run, 2)


async def test_ninjatrader_reconnect_asks_only_for_what_was_missed(nt):
    p, b, s = nt
    run = asyncio.create_task(p.run(s, at("09:35") + .5))
    await b.open()
    b.send(t="bars_done", ticks_from=at("09:00"))
    assert json.loads(await asyncio.wait_for(b.r.readline(), 2))["after"] == at("09:35") + .5
    assert s.bars is None                   # history is not loaded twice
    b.send(t="resumed", ok=False)
    await until(lambda: any(x.startswith("gap") for x in s.said))
    run.cancel()


async def test_ninjatrader_wrong_chart_is_refused(nt):
    p, b, s = nt
    run = asyncio.create_task(p.run(s, None))
    await b.open("ES 03-27")
    with pytest.raises(ProviderError, match="ES 03-27"):
        await asyncio.wait_for(run, 2)


# ------------------------------------------------------------------ Databento
def trade(ts, px, size=1):
    return db.TradeMsg(publisher_id=1, instrument_id=1, ts_event=int(ts * 1e9), price=int(px * 1e9),
                       size=size, action=db.Action.TRADE, side=db.Side.ASK, depth=0, ts_recv=int(ts * 1e9), flags=0,
                       ts_in_delta=0, sequence=0)


class FakeLive:
    made: list = []

    def __init__(self, **kw):
        self.kw, self.ended = kw, None
        FakeLive.made.append(self)

    def subscribe(self, **kw): self.sub = kw
    def add_callback(self, cb, exc=None): self.cb = cb
    def start(self): self.ended = asyncio.get_running_loop().create_future()
    async def wait_for_close(self): return await self.ended
    def terminate(self): pass


@pytest.fixture
def dbn(monkeypatch):
    FakeLive.made = []
    monkeypatch.setattr(db, "Live", FakeLive)
    monkeypatch.setattr(databento_live, "fetch_history", lambda k, s: premarket())
    monkeypatch.setattr(base, "now_utc", lambda: at("09:31"))
    monkeypatch.setattr(databento_live.time, "time", lambda: at("09:31"))
    monkeypatch.setenv("NQA_DATABENTO_API_KEY", "db-test")
    cfg = Settings()
    cfg.data.provider = "databento"
    return make_provider(cfg, "MNQH7")


async def test_databento_subscribes_to_trades_from_the_open(dbn):
    s = Sink()
    run = asyncio.create_task(dbn.run(s, None))
    await until(lambda: s.said)
    live = FakeLive.made[0]
    assert live.sub["schema"] == "trades" and live.sub["symbols"] == ["MNQH7"]
    assert live.sub["start"].timestamp() == pytest.approx(at("09:30"), abs=1e-3)
    live.cb(trade(at("09:30") + 1, 27674.25, 3))
    await until(lambda: s.ticks)
    t = s.ticks[0]
    assert (t.price, t.size) == (27674.25, 3) and t.ts == pytest.approx(at("09:30") + 1)
    live.ended.set_result(None)
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(run, 2)


async def test_databento_resumes_after_the_last_trade(dbn):
    s = Sink()
    run = asyncio.create_task(dbn.run(s, at("09:40") + .25))
    await until(lambda: s.said)
    assert FakeLive.made[0].sub["start"].timestamp() == pytest.approx(at("09:40") + .25, abs=1e-3)
    assert s.bars is None
    run.cancel()


async def test_databento_without_a_key_says_so(dbn, monkeypatch):
    monkeypatch.setattr(secrets, "get", lambda n: None)
    with pytest.raises(ProviderError, match="API key"):
        await dbn.run(Sink(), None)


def test_databento_system_records(dbn):
    s = Sink()
    beat = types.new_class("Beat", (), {})
    fake = types.SimpleNamespace(TradeMsg=db.TradeMsg, SystemMsg=beat, ErrorMsg=db.ErrorMsg)
    dbn.dispatch([beat(), trade(at("09:31"), 27700)], s, fake)
    assert s.beats == 1 and len(s.ticks) == 1


def test_no_provider_can_trade():
    """Nothing in the package may contain an order call."""
    import re
    from pathlib import Path

    import nqa
    bad = re.compile(r"(place|submit|send|cancel|modify)_?order|order/place|SubmitOrder|EnterLong|"
                     r"EnterShort|AtmStrategy|CreateOrder", re.I)
    root = Path(nqa.__file__).parents[1]
    hits = [p for d in ("nqa", "windows") for p in (root / d).rglob("*")
            if p.suffix in (".py", ".cs", ".ps1") and bad.search(p.read_text(encoding="utf-8"))]
    assert not hits
    assert ninjatrader.NinjaTraderProvider.run_kind == "LIVE"
