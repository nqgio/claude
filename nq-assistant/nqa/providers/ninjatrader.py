"""Receives trades from the NqaBridge indicator running inside NinjaTrader 8 on this PC.

Line-delimited JSON over 127.0.0.1. The indicator only reads market data; there is no message in
either direction that could carry an order.
  bridge -> app: hello{instrument} | bar{ts,o,h,l,c,v} | bars_done{ticks_from} | tick{ts,p,s} | hb | resumed{ok}
  app -> bridge: resume{after}     (after = time of the last trade processed, or 0)
"""
from __future__ import annotations

import asyncio
import json

from ..bars import Bar, Tick
from .base import Provider, ProviderError, split_history


class NinjaTraderProvider(Provider):
    name, exact_resume = "ninjatrader", True

    async def run(self, sink, resume_from) -> None:
        conn: asyncio.Queue = asyncio.Queue(maxsize=1)

        async def on_client(reader, writer) -> None:
            if conn.full():
                writer.close()              # one bridge at a time
                return
            conn.put_nowait((reader, writer))

        try:
            server = await asyncio.start_server(on_client, "127.0.0.1",
                                                self.cfg.data.ninjatrader_port, limit=1 << 20)
        except OSError as e:
            raise ProviderError(f"Port {self.cfg.data.ninjatrader_port} is in use: {e}") from e
        writer = None
        try:
            reader, writer = await conn.get()
            conn.put_nowait(None)           # keep the slot taken
            await self._read(reader, writer, sink, resume_from)
        finally:
            server.close()
            if writer:
                writer.close()

    async def _read(self, reader, writer, sink, resume_from) -> None:
        bars: list[Bar] = []
        tail = b""
        while True:
            chunk = await asyncio.wait_for(reader.read(1 << 18), timeout=15)
            if not chunk:
                raise ConnectionError("NinjaTrader bridge disconnected")
            *lines, tail = (tail + chunk).split(b"\n")
            ticks: list[Tick] = []
            for raw in lines:
                m = json.loads(raw)
                t = m["t"]
                if t == "tick":
                    ticks.append(Tick(m["ts"], m["p"], max(1, m["s"])))
                elif t == "hb":
                    sink.on_heartbeat()
                elif t == "bar":
                    bars.append(Bar(int(m["ts"]), m["o"], m["h"], m["l"], m["c"], int(m["v"])))
                elif t == "hello":
                    root = m["instrument"].split()[0]
                    want = self.cfg.risk.instrument
                    if root != want:
                        raise ProviderError(f"NinjaTrader chart is {m['instrument']}, but the app "
                                            f"is set to {want}")
                    sink.on_connected(f"NinjaTrader, {m['instrument']}")
                elif t == "bars_done":
                    after = resume_from
                    if after is None:
                        bars, after = split_history(self.cfg, bars, m["ticks_from"])
                        sink.on_history(bars)
                    bars = []
                    writer.write(json.dumps({"t": "resume", "after": after}).encode() + b"\n")
                    await writer.drain()
                elif t == "resumed" and not m["ok"]:
                    sink.on_gap("NinjaTrader could not resend the missed trades")
            if ticks:
                sink.on_ticks(ticks)
