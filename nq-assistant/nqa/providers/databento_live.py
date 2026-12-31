"""Databento CME Globex MDP 3.0 trades. A market-data-only service: the key cannot trade."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from .. import secrets
from ..bars import Bar, Tick
from .base import Provider, ProviderError, split_history

log = logging.getLogger("nqa.databento")
DATASET = "GLBX.MDP3"
PX = 1e9                    # Databento prices are integers in units of 1e-9


def to_tick(rec) -> Tick:
    return Tick(rec.ts_event / 1e9, rec.price / PX, max(1, rec.size))


def fetch_history(key: str, symbol: str, days: int = 5) -> list[Bar]:
    """1-minute bars for the previous sessions, up to whatever the archive already has."""
    import databento as db
    h = db.Historical(key)
    end = h.metadata.get_dataset_range(DATASET)
    end = (end.get("schema", {}).get("ohlcv-1m") or end)["end"]
    start = int((time.time() - days * 86400) * 1e9)
    store = h.timeseries.get_range(dataset=DATASET, schema="ohlcv-1m", symbols=[symbol],
                                   stype_in="raw_symbol", start=start, end=end)
    return [Bar(r.ts_event // 1_000_000_000, r.open / PX, r.high / PX, r.low / PX, r.close / PX,
                r.volume) for r in store]


class DatabentoProvider(Provider):
    name = "databento"

    async def run(self, sink, resume_from) -> None:
        import databento as db
        key = secrets.get("databento_api_key")
        if not key:
            raise ProviderError("No Databento API key saved. Add it in Settings.")
        loop = asyncio.get_running_loop()
        if resume_from is None:
            try:
                bars = await asyncio.to_thread(fetch_history, key, self.symbol)
            except db.BentoClientError as e:
                raise ProviderError(f"Databento rejected the history request: {e}") from e
            # Live replay reaches back 24 hours, enough to bridge the archive's lag.
            bars, start_s = split_history(self.cfg, bars, time.time() - 23.5 * 3600)
            sink.on_history(bars)
            start = int(start_s * 1e9)
        else:
            start = int(resume_from * 1e9) + 1
        queue: asyncio.Queue = asyncio.Queue()

        def on_record(rec) -> None:             # runs on Databento's own thread
            loop.call_soon_threadsafe(queue.put_nowait, rec)

        client = db.Live(key=key, heartbeat_interval_s=5)
        try:
            await asyncio.to_thread(
                client.subscribe, dataset=DATASET, schema="trades", symbols=[self.symbol],
                stype_in="raw_symbol", start=datetime.fromtimestamp(start / 1e9, timezone.utc))
            client.add_callback(on_record, lambda e: on_record(e))
            client.start()
            sink.on_connected(f"Databento live trades, {self.symbol}")
            closed = asyncio.ensure_future(client.wait_for_close())
            while True:
                got = asyncio.ensure_future(queue.get())
                await asyncio.wait({got, closed}, return_when=asyncio.FIRST_COMPLETED)
                if not got.done():
                    got.cancel()
                    closed.result()             # re-raises the reason when there is one
                    raise ConnectionError("Databento closed the connection")
                batch = [got.result()]
                while not queue.empty():
                    batch.append(queue.get_nowait())
                self.dispatch(batch, sink, db)
        except db.BentoError as e:
            if "auth" in str(e).lower():
                raise ProviderError(f"Databento sign-in failed: {e}") from e
            raise ConnectionError(str(e)) from e
        finally:
            client.terminate()

    def dispatch(self, batch: list, sink, db) -> None:
        ticks = []
        for r in batch:
            if isinstance(r, db.TradeMsg):
                ticks.append(to_tick(r))
            elif isinstance(r, db.SystemMsg):
                sink.on_heartbeat()
            elif isinstance(r, db.ErrorMsg):
                raise ConnectionError(f"Databento: {r.err}")
            elif isinstance(r, Exception):
                raise r
        if ticks:
            sink.on_ticks(ticks)
