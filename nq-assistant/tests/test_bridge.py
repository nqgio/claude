"""Runs the real NinjaTrader bridge source against stand-ins for NinjaTrader's own types, talking to
the real provider. It checks the bridge's logic, not that it compiles inside NinjaTrader."""
import asyncio
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pytest

from nqa.config import Settings
from nqa.providers import base, make_provider
from nqa.timeutil import ET

from conftest import at
from test_providers import Sink, until

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not (shutil.which("mcs") and shutil.which("mono")),
                                reason="needs the Mono C# compiler")


@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    out = tmp_path_factory.mktemp("bridge") / "bridge.exe"
    subprocess.run(["mcs", "-langversion:7", "-warnaserror", f"-out:{out}",
                    "-r:System.ComponentModel.DataAnnotations.dll", str(ROOT / "windows/NqaBridge.cs"),
                    str(ROOT / "tests/ntstub/Stub.cs")], check=True)
    return out


def et(ts):
    return datetime.fromtimestamp(ts, ET).strftime("%Y-%m-%dT%H:%M:%S.%f")


async def test_bridge_end_to_end(exe, unused_tcp_port, monkeypatch):
    # The bridge notes when it went live with the real clock, so the script plays at today's time.
    now = time.time()
    minute = now // 60 * 60
    monkeypatch.setattr(base, "now_utc", lambda: at("09:20"))
    cfg = Settings()
    cfg.data.provider, cfg.data.ninjatrader_port = "ninjatrader", unused_tcp_port
    p = await asyncio.create_subprocess_exec("mono", str(exe), str(unused_tcp_port),
                                             stdin=asyncio.subprocess.PIPE)

    def say(*lines):
        p.stdin.write("".join(x + "\n" for x in lines).encode())

    s = Sink()
    run = asyncio.create_task(make_provider(cfg, "MNQH7").run(s, None))
    try:
        closes = [minute - 60 * i for i in range(5, -1, -1)]
        say(*(f"bar {et(t)} 27700.25 27710 27690.5 27705 100" for t in closes), "live")
        say(f"last {et(now + .01)} 27705.25 2", f"last {et(now + .01)} 27705.5 1")
        await asyncio.sleep(0.4)
        assert s.bars is None               # waits for the current candle to be complete
        end = minute + 60
        say(f"bar {et(end)} 27705 27711.25 27704.75 27706 80",
            f"last {et(end)} 27706.25 3", f"last {et(end + .5)} 27707 4")
        await until(lambda: len(s.ticks) >= 2, 800)
        # History uses opening times and ends exactly where the trades begin.
        assert [b.ts for b in s.bars] == [t - 60 for t in closes] + [minute]
        assert (s.bars[-1].h, s.bars[0].o) == (27711.25, 27700.25)
        assert [(t.price, t.size) for t in s.ticks] == [(27706.25, 3), (27707, 4)]
        await until(lambda: s.beats, 300)

        # The app restarts: only the trades it missed are sent again, including equal timestamps.
        done = s.ticks[0].ts
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        say(f"last {et(end + .5)} 27708 5")
        again = Sink()
        run = asyncio.create_task(make_provider(cfg, "MNQH7").run(again, done))
        await until(lambda: len(again.ticks) >= 2, 800)
        assert [t.price for t in again.ticks] == [27707, 27708]
        assert again.bars is None and not any(x.startswith("gap") for x in again.said)
        say("quit")
        await asyncio.wait_for(p.wait(), 5)         # its threads end with the indicator
    finally:
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        if p.returncode is None:
            p.kill()
