import time

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from nqa import secrets
from nqa.config import Settings, load_settings
from nqa.server import create_app
from nqa.store import Store

BASE = "http://127.0.0.1:8787"


@pytest.fixture
def client(monkeypatch):
    vault = {}
    monkeypatch.setattr(secrets, "get", vault.get)
    monkeypatch.setattr(secrets, "put", lambda n, v: vault.__setitem__(n, v))
    cfg = Settings()
    cfg.data.sim_scenario, cfg.data.sim_speed = "short", 300
    cfg.notify.sound = cfg.notify.desktop = False
    with TestClient(create_app(cfg, Store(":memory:")), base_url=BASE) as c:
        c.vault = vault
        yield c


def wait(c, f, s=10):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if (v := c.get("/api/view").json()) and f(v):
            return v
        time.sleep(0.05)
    raise AssertionError(v["feed"])


def test_other_websites_are_refused(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/health", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/health", headers={"host": "evil.example:8787"}).status_code == 403
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("ws://127.0.0.1:8787/ws",
                                      headers={"origin": "https://evil.example"}):
            pass


def test_stream_sends_history_then_changes(client):
    with client.websocket_connect("ws://127.0.0.1:8787/ws") as ws:
        first = ws.receive_json()
        while first["bars_total"] == 0:
            first = ws.receive_json()
        assert first["simulated"] and first["run"].startswith("SIM-") and first["symbol"]
        n = first["bars_total"]
        for _ in range(60):
            m = ws.receive_json()
            if "new_bars" in m:
                break
        assert m["bars_total"] > n and m["new_bars"][-1][0] > 0 and "bars" not in m


def test_simulation_fills_the_journal(client):
    v = wait(client, lambda v: v["feed"]["state"] == "finished", 40)
    assert v["summary"]["entries"] >= 1
    s = client.get("/api/setups", params={"kind": "SIM"}).json()
    hit = next(x for x in s if x["model"])
    assert client.get("/api/setups").json() == []
    svg = client.get(f"/api/setups/{hit['run']}/{hit['id']}/chart.svg")
    assert svg.status_code == 200 and svg.text.startswith("<svg")
    for q in ("csv?what=setups", "csv?what=trades", "xlsx?"):
        r = client.get(f"/api/export.{q}&kind=SIM")
        assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert client.post(f"/api/setups/{hit['run']}/{hit['id']}/analyse").status_code == 409


def test_settings_roundtrip_and_validation(client):
    d = client.get("/api/settings").json()
    s = d["settings"]
    s["risk"]["max_risk_per_trade"] = 150
    r = client.put("/api/settings", json=s).json()
    assert r == {"restarted_feed": False, "needs_app_restart": False}
    assert load_settings().risk.max_risk_per_trade == 150
    s["strategy"]["model_c"] = False
    assert client.put("/api/settings", json=s).json()["restarted_feed"]
    s["strategy"]["entry_fib"] = 0.9        # deeper than the zone
    bad = client.put("/api/settings", json=s)
    assert bad.status_code == 422 and "entry_fib" in bad.json()["detail"][0]["msg"]
    assert load_settings().strategy.entry_fib == 0.5


def test_secrets_are_write_only(client):
    assert client.put("/api/secrets/discord_webhook", json={"value": "http://x"}).status_code == 422
    hook = "https://discord.com/api/webhooks/1/abc"
    r = client.put("/api/secrets/discord_webhook", json={"value": hook})
    assert r.json()["discord_webhook"] is True and client.vault["discord_webhook"] == hook
    assert "abc" not in client.get("/api/settings").text
    assert client.put("/api/secrets/password", json={"value": "x"}).status_code == 404


def test_bias_trades_and_outage(client):
    wait(client, lambda v: v["feed"]["state"] == "live")
    assert client.post("/api/bias", json={"value": "Bearish"}).json()["bias"] == "Bearish"
    assert client.get("/api/view").json()["bias"]["manual"] == "Bearish"
    client.post("/api/bias", json={"value": None})
    t = {"direction": "short", "contracts": 1, "entry": 27674, "stop": 27722, "target": 27628}
    n = client.post("/api/trades", json=t).json()["n"]
    assert client.get("/api/view").json()["day"]["trades"] == 1
    client.patch(f"/api/trades/{n}", json={"exit": 27628})
    assert client.get("/api/view").json()["day"]["realized"] == pytest.approx(46 * 2 - 1.5)
    assert client.get("/api/trades").json() == [] and len(
        client.get("/api/trades", params={"kind": "SIM"}).json()) == 1
    assert client.delete(f"/api/trades/{n}").status_code == 200
    assert client.delete(f"/api/trades/{n}").status_code == 404
    assert client.post("/api/trades", json=t | {"contracts": 0}).status_code == 422
    client.post("/api/simulate-outage", json={"seconds": 3})
    wait(client, lambda v: v["feed"]["state"] == "stale")
    wait(client, lambda v: v["feed"]["state"] == "live")


def test_test_notification_reports_failures(client):
    client.app.state.rt.cfg.notify.desktop = True
    r = client.post("/api/test-notification", json={"stage": "entry"}).json()
    assert set(r["channels"]) == {"desktop"}
    assert client.post("/api/test-notification", json={"stage": "buy"}).status_code == 422
