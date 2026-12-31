"""Journal, notifications, news and AI review."""
import asyncio
import io
import json
import time
from datetime import datetime

import httpx
import pytest
from conftest import CANDLE1, DAY, LEADIN, Rig, at

from nqa import chart, secrets
from nqa.ai import ASPECTS, Analyst, build_input
from nqa.config import AiCfg, NewsCfg, NotifyCfg, Settings
from nqa.news import Calendar, parse
from nqa.notify import desktop, messages, sounds
from nqa.notify.dispatcher import Dispatcher
from nqa.store import Store, journal_rows, to_csv, to_xlsx, trade_rows


def snap(kind="entry"):
    r = Rig()
    r.play("09:30", [*LEADIN, CANDLE1, [27670, 27673, 27674, 27671]])
    return next(e.data for e in r.events if e.kind == kind and e.data["direction"] == "short"), r


# ---------------------------------------------------------------- wording
def test_entry_message_has_everything_needed():
    d, _ = snap()
    title, body = messages.entry("MNQ", d)
    assert title == "MNQ | POTENTIAL SHORT ENTRY"
    for part in ("Entry model: A - ", "Current price: 27,674", "Entry zone: 27,674–27,692.86",
                 "Stop loss: 27,722", "TP1: 27,628", "Size: ", "Time: 9:35",
                 "Review chart before executing."):
        assert part in body, part


def test_no_trade_message_when_one_contract_is_too_much():
    cfg = Settings()
    cfg.risk.max_risk_per_trade = 50        # the stop is 48 points = $96 on MNQ
    r = Rig(cfg)
    r.play("09:30", [*LEADIN, CANDLE1, [27670, 27673, 27674, 27671]])
    title, body = messages.entry("MNQ", next(e.data for e in r.events if e.kind == "entry"))
    assert "NO TRADE" in title and "NO TRADE" in body and "Size:" not in body


def test_other_messages():
    d, _ = snap("developing")
    assert messages.developing("NQ", d)[0] == "NQ | BEARISH SETUP DEVELOPING"
    d, _ = snap("armed")
    assert "rejection confirmed" in messages.armed("NQ", d)[1]
    t, b = messages.invalidated("NQ", d | {"reason": "Price broke the original sweep high"})
    assert "CANCELLED" in t and "sweep high" in b


# ---------------------------------------------------------------- journal
def test_notification_is_claimed_once_even_after_a_restart(tmp_path):
    s = Store(tmp_path / "j.db")
    assert s.claim("LIVE", "x", "entry", 1, "t", "b", "sent")
    assert s.claim("LIVE", "x", "entry", 2, "t", "b", "sent") is None
    assert Store(tmp_path / "j.db").claim("LIVE", "x", "entry", 3, "t", "b", "sent") is None
    assert s.claim("SIM-1", "x", "entry", 3, "t", "b", "sent")


def test_trades_pnl_and_day_state():
    s = Store(":memory:")
    base = {"date": str(DAY), "instrument": "MNQ", "direction": "short", "contracts": 2,
            "accounts": 3, "entry_ts": 1.0, "entry": 27674.0, "commission": 3.0, "notes": "=1+1"}
    n = s.add_trade("LIVE", base)
    s.add_trade("SIM-1", base)
    assert s.day_state("LIVE", str(DAY)).trades == 1 and s.trades()[0]["pnl_per_account"] is None
    s.update_trade(n, {"exit": 27624.0, "exit_ts": 2.0})
    t = s.trades()[0]
    assert (t["points"], t["pnl_per_account"], t["pnl_total"]) == (50, 197, 591)
    assert s.day_state("LIVE", str(DAY)).realized == 197 and len(s.trades("SIM")) == 1
    csv = to_csv(trade_rows(s.trades()))
    assert "'=1+1" in csv, "a note must not become a spreadsheet formula"


def test_exports_open_and_contain_the_setup():
    from openpyxl import load_workbook
    d, _ = snap()
    s = Store(":memory:")
    s.save_setup("LIVE", "MNQ", "MNQH2027", d, 1.0, {"bars": []})
    rows = journal_rows(s.setups())
    r = rows[0]
    assert r["Entry model"].startswith("A") and r["Stop"] == 27722 and r["Fib 0.705"] == 27692.86
    assert r["Rejection O/H/L/C"] == "27660.00/27685.00/27660.00/27670.00"
    wb = load_workbook(io.BytesIO(to_xlsx({"Detected setups": rows, "Trades I confirmed": []})))
    ws = wb["Detected setups"]
    assert ws.max_row == 2 and [c.value for c in ws[1]] == list(r)
    assert wb["Trades I confirmed"]["A1"].value == "No records yet"


def test_chart_snapshot_is_valid_svg():
    import xml.etree.ElementTree as ET
    d, r = snap()
    out = chart.svg("MNQH2027", d, [b.to_list() for b in r.e.bars[-60:]])
    ET.fromstring(out)
    assert "27,674.00" in out and "Stop" in out and "nan" not in out


# ---------------------------------------------------------------- delivery
@pytest.fixture
def sender(monkeypatch):
    calls = {"desktop": [], "sound": [], "web": []}
    monkeypatch.setattr(desktop, "show", lambda *a: calls["desktop"].append(a))
    monkeypatch.setattr(sounds, "play", lambda s: calls["sound"].append(s))
    monkeypatch.setenv("NQA_DISCORD_WEBHOOK", "https://discord.com/api/webhooks/1/SECRET")
    monkeypatch.setenv("NQA_NTFY_TOPIC", "my-topic")
    cfg = NotifyCfg(discord=True, phone=True)
    d = Dispatcher(lambda: cfg, "http://127.0.0.1:8787/")
    calls["reply"] = lambda req: httpx.Response(204)

    async def handle(req):
        calls["web"].append((str(req.url), json.loads(req.content)))
        r = calls["reply"](req)
        return await r if asyncio.iscoroutine(r) else r

    d.http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return d, calls


async def deliver(d, **kw):
    fut = asyncio.get_running_loop().create_future()
    d.send("entry", "T", "B", done=lambda ch, ms: fut.set_result((ch, ms)), **kw)
    return await asyncio.wait_for(fut, 12)


async def test_all_channels(sender):
    d, calls = sender
    ch, ms = await deliver(d)
    assert ch == dict.fromkeys(("sound", "desktop", "discord", "phone"), "ok") and ms < 100
    urls = [u for u, _ in calls["web"]]
    assert urls == ["https://discord.com/api/webhooks/1/SECRET", "https://ntfy.sh"]
    assert calls["web"][0][1]["embeds"][0]["title"] == "T"
    assert calls["web"][0][1]["allowed_mentions"] == {"parse": []}


async def test_simulated_alerts_stay_on_this_computer(sender):
    d, calls = sender
    await deliver(d, remote=False)
    assert calls["web"] == [] and calls["desktop"]


async def test_a_failing_channel_does_not_hold_up_the_others(sender):
    d, calls = sender

    async def slow_fail():
        await asyncio.sleep(0.5)
        return httpx.Response(400)

    calls["reply"] = lambda r: slow_fail()
    t = time.perf_counter()
    d.send("entry", "T", "B")
    while not calls["desktop"]:
        await asyncio.sleep(0.005)
    assert time.perf_counter() - t < 0.3
    ch, _ = await deliver(d)
    assert ch["desktop"] == "ok" and ch["discord"].startswith("failed") and "SECRET" not in str(ch)


async def test_rate_limit_is_retried_but_a_timeout_is_not(sender):
    d, calls = sender
    left = [httpx.Response(429, headers={"retry-after": "0.05"})] * 2
    calls["reply"] = lambda r: left.pop() if left else httpx.Response(204)
    ch, _ = await deliver(d)
    assert ch["discord"] == ch["phone"] == "ok" and len(calls["web"]) == 4
    calls["web"].clear()

    def timeout(req):
        raise httpx.ReadTimeout("slow", request=req)

    calls["reply"] = timeout
    ch, _ = await deliver(d)
    assert "ReadTimeout" in ch["discord"] and len(calls["web"]) == 2, "it may have been delivered"


def test_sounds_are_distinct_wav_files():
    import wave
    folder = sounds.ensure()
    data = {}
    for f in folder.glob("*.wav"):
        with wave.open(str(f)) as w:
            data[f.stem] = w.readframes(w.getnframes())
    assert {"developing", "armed", "entry", "invalidated"} <= data.keys()
    assert len(set(data.values())) == len(data)


# ---------------------------------------------------------------- news
RAW = [{"title": "Core CPI m/m", "country": "USD", "date": "2026-12-30T08:30:00-05:00",
        "impact": "High", "forecast": "0.3%", "previous": "0.2%"},
       {"title": "ISM", "country": "USD", "date": "2026-12-30T10:00:00-05:00", "impact": "High"},
       {"title": "PMI", "country": "EUR", "date": "2026-12-30T10:00:00-05:00", "impact": "High"},
       {"title": "Minor", "country": "USD", "date": "2026-12-30T10:00:00-05:00", "impact": "Low"},
       {"title": "Broken", "country": "USD", "date": "soon", "impact": "High"}]


def test_news_filter_and_warnings():
    assert [e["title"] for e in parse(RAW, NewsCfg())] == ["Core CPI m/m", "ISM"]
    c = Calendar(NewsCfg())
    assert c.view(at("09:00"))["status"] == "unavailable", "unknown must not look like 'no news'"
    c.raw, c.fetched = RAW, at("08:00")
    assert [e["title"] for e in c.view(at("09:00"))["events"]] == ["ISM"]
    due = lambda a, b: [(e["title"], m) for e, m in c.due(at(a), at(b))]  # noqa: E731
    assert due("09:44", "09:45") == [("ISM", 15)] and due("09:45", "09:46") == []
    assert due("09:54", "09:55") == [("ISM", 5)]
    next_week = datetime(2027, 1, 4, 14).timestamp()
    assert c.view(next_week)["status"] == "unavailable"


# ---------------------------------------------------------------- AI
def reply(**kw):
    d = {"summary": "Clean sweep.", "opinion": "neutral", "reasons_to_avoid": [], "aspects": [
        {"name": a, "rating": "mixed", "why": "x"} for a in ASPECTS]}
    return {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-6",
            "content": [{"type": "text", "text": json.dumps(d)}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 5000, "output_tokens": 2000}} | kw


def ai_client(handler):
    import anthropic
    import httpx2
    return anthropic.AsyncAnthropic(api_key="k", max_retries=0, http_client=httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler)))


async def test_ai_review_request_and_answer():
    import httpx2
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content), path=req.url.path, beta=req.headers["anthropic-beta"])
        return httpx2.Response(200, json=reply())

    d, r = snap("armed")
    text = build_input(d, [b.to_list() for b in r.e.bars],
                       [l.to_dict() for l in r.e.book.levels.values()], r.e.bias_detail)
    a = Analyst(AiCfg())
    out = await a.analyse(text, ai_client(handler))
    assert out["opinion"] == "neutral" and out["cost_usd"] == pytest.approx(0.06)
    assert seen["path"] == "/v1/messages" and seen["model"] == "claude-opus-5-6"
    assert seen["output_config"]["format"]["type"] == "json_schema"
    assert "0.705" in seen["messages"][0]["content"] and len(text) < 20000


@pytest.mark.parametrize("status,body,want", [
    (401, {"type": "error", "error": {"type": "authentication_error", "message": "x"}}, "API key"),
    (529, {"type": "error", "error": {"type": "overloaded_error", "message": "x"}}, "529"),
    (200, reply(stop_reason="refusal", content=[]), "refusal"),
    (200, reply(content=[{"type": "text", "text": "{}"}]), "malformed")])
async def test_ai_failures_become_a_message(status, body, want):
    import httpx2
    out = await Analyst(AiCfg()).analyse(
        "{}", ai_client(lambda r: httpx2.Response(status, json=body)))
    assert want in out["error"]


async def test_ai_daily_limit_and_missing_key(monkeypatch):
    monkeypatch.setattr(secrets, "get", lambda n: None)
    a = Analyst(AiCfg(max_calls_per_day=1))
    assert "No Anthropic API key" in (await a.analyse("{}"))["error"]
    a.calls, a.day = 1, datetime.now().date()
    assert "Daily limit" in (await a.analyse("{}"))["error"]
