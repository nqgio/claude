"""SQLite journal. `run` separates live results from every simulation or replay."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
from pathlib import Path

from .contracts import SPECS
from .risk import DayState

SCHEMA = """
CREATE TABLE IF NOT EXISTS setups(
  run TEXT, id TEXT, date TEXT, instrument TEXT, symbol TEXT, direction TEXT, state TEXT,
  model TEXT, data TEXT NOT NULL, ai TEXT, chart TEXT, updated REAL, PRIMARY KEY(run, id));
CREATE TABLE IF NOT EXISTS notifications(
  n INTEGER PRIMARY KEY, run TEXT, setup_id TEXT, stage TEXT, ts REAL, title TEXT, body TEXT,
  status TEXT, channels TEXT, latency_ms REAL, UNIQUE(run, setup_id, stage));
CREATE TABLE IF NOT EXISTS trades(
  n INTEGER PRIMARY KEY, run TEXT, setup_id TEXT, date TEXT, instrument TEXT, direction TEXT,
  contracts INTEGER, accounts INTEGER, entry_ts REAL, entry REAL, stop REAL, target REAL,
  exit_ts REAL, exit REAL, commission REAL, notes TEXT);
CREATE TABLE IF NOT EXISTS sessions(run TEXT, date TEXT, data TEXT, PRIMARY KEY(run, date));
"""
TRADE_FIELDS = ("setup_id", "date", "instrument", "direction", "contracts", "accounts", "entry_ts",
                "entry", "stop", "target", "exit_ts", "exit", "commission", "notes")


class Store:
    def __init__(self, path: Path | str) -> None:
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        if str(path) != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self.lock, self.db:
            return self.db.execute(sql, args).fetchall()

    # ---- setups
    def save_setup(self, run: str, instrument: str, symbol: str, d: dict, now: float,
                   chart: dict | None = None) -> None:
        model = d["signal"]["model"] if d.get("signal") else None
        self._q("""INSERT INTO setups(run,id,date,instrument,symbol,direction,state,model,data,chart,
                   updated) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run,id) DO UPDATE SET
                   state=excluded.state, model=excluded.model, data=excluded.data,
                   chart=COALESCE(excluded.chart, chart), updated=excluded.updated""",
                (run, d["id"], d["date"], instrument, symbol, d["direction"], d["state"], model,
                 json.dumps(d), json.dumps(chart) if chart else None, now))

    def save_ai(self, run: str, sid: str, ai: dict) -> None:
        self._q("UPDATE setups SET ai=? WHERE run=? AND id=?", (json.dumps(ai), run, sid))

    def ai(self, run: str, sid: str) -> dict | None:
        r = self._q("SELECT ai FROM setups WHERE run=? AND id=?", (run, sid))
        return json.loads(r[0]["ai"]) if r and r[0]["ai"] else None

    @staticmethod
    def _setup(r: sqlite3.Row, chart: bool = False) -> dict:
        d = {k: r[k] for k in ("run", "id", "date", "instrument", "symbol", "direction", "state",
                               "model")}
        d |= {"data": json.loads(r["data"]), "ai": json.loads(r["ai"]) if r["ai"] else None,
              "has_chart": bool(r["chart"])}
        if chart:
            d["chart"] = json.loads(r["chart"]) if r["chart"] else None
        return d

    def setups(self, kind: str = "LIVE", limit: int = 500, run: str | None = None) -> list[dict]:
        where, arg = ("run=?", run) if run else ("run LIKE ?", f"{kind}%")
        return [self._setup(r) for r in self._q(
            f"SELECT * FROM setups WHERE {where} ORDER BY date DESC, updated DESC LIMIT ?",
            (arg, limit))]

    def setup(self, run: str, sid: str) -> dict | None:
        r = self._q("SELECT * FROM setups WHERE run=? AND id=?", (run, sid))
        return self._setup(r[0], chart=True) if r else None

    # ---- notifications
    def claim(self, run: str, setup_id: str, stage: str, ts: float, title: str, body: str,
              status: str) -> int | None:
        """Reserve a notification. Returns None when it already exists, even after a restart."""
        with self.lock, self.db:
            c = self.db.execute(
                "INSERT OR IGNORE INTO notifications(run,setup_id,stage,ts,title,body,status) "
                "VALUES(?,?,?,?,?,?,?)", (run, setup_id, stage, ts, title, body, status))
            return c.lastrowid if c.rowcount else None

    def notified(self, run: str, setup_id: str) -> set[str]:
        return {r["stage"] for r in self._q(
            "SELECT stage FROM notifications WHERE run=? AND setup_id=? AND status='sent'",
            (run, setup_id))}

    def delivered(self, n: int, channels: dict, latency_ms: float) -> None:
        self._q("UPDATE notifications SET channels=?, latency_ms=? WHERE n=?",
                (json.dumps(channels), latency_ms, n))

    def notifications(self, limit: int = 100, run: str | None = None) -> list[dict]:
        w, a = ("WHERE run=?", (run, limit)) if run else ("", (limit,))
        out = [dict(r) for r in self._q(
            f"SELECT * FROM notifications {w} ORDER BY n DESC LIMIT ?", a)]
        for d in out:
            d["channels"] = json.loads(d["channels"]) if d["channels"] else {}
        return out

    # ---- trades the user confirmed by hand
    def add_trade(self, run: str, t: dict) -> int:
        vals = [t.get(k) for k in TRADE_FIELDS]
        with self.lock, self.db:
            return self.db.execute(
                f"INSERT INTO trades(run,{','.join(TRADE_FIELDS)}) "
                f"VALUES(?{',?' * len(TRADE_FIELDS)})", (run, *vals)).lastrowid

    def update_trade(self, n: int, t: dict) -> bool:
        keys = [k for k in TRADE_FIELDS if k in t]
        if not keys:
            return False
        with self.lock, self.db:
            return self.db.execute(
                f"UPDATE trades SET {','.join(k + '=?' for k in keys)} WHERE n=?",
                (*[t[k] for k in keys], n)).rowcount > 0

    def delete_trade(self, n: int) -> bool:
        with self.lock, self.db:
            return self.db.execute("DELETE FROM trades WHERE n=?", (n,)).rowcount > 0

    def trades(self, kind: str = "LIVE", limit: int = 1000, date: str | None = None) -> list[dict]:
        rows = self._q("SELECT * FROM trades WHERE run LIKE ? AND (? IS NULL OR date=?) "
                       "ORDER BY entry_ts DESC LIMIT ?", (f"{kind}%", date, date, limit))
        return [dict(r) | trade_pnl(dict(r)) for r in rows]

    def day_state(self, run: str, date: str) -> DayState:
        rows = [dict(r) for r in self._q("SELECT * FROM trades WHERE run=? AND date=?", (run, date))]
        return DayState(len(rows), sum(trade_pnl(r)["pnl_per_account"] or 0 for r in rows))

    # ---- sessions
    def save_session(self, run: str, date: str, data: dict) -> None:
        self._q("INSERT OR REPLACE INTO sessions VALUES(?,?,?)", (run, date, json.dumps(data)))

    def sessions(self, kind: str = "LIVE", limit: int = 250) -> list[dict]:
        return [{"run": r["run"], "date": r["date"]} | json.loads(r["data"]) for r in self._q(
            "SELECT * FROM sessions WHERE run LIKE ? ORDER BY date DESC LIMIT ?", (f"{kind}%", limit))]


def trade_pnl(t: dict) -> dict:
    if t["exit"] is None:
        return {"points": None, "pnl_per_account": None, "pnl_total": None}
    pts = (t["entry"] - t["exit"]) * (1 if t["direction"] == "short" else -1)
    one = pts * SPECS[t["instrument"]].point_value * t["contracts"] - (t["commission"] or 0)
    return {"points": pts, "pnl_per_account": round(one, 2),
            "pnl_total": round(one * (t["accounts"] or 1), 2)}


# -------------------------------------------------------------------------------------- export
def journal_rows(setups: list[dict]) -> list[dict]:
    from .timeutil import et
    t = lambda x: et(x).strftime("%H:%M:%S") if x else ""  # noqa: E731
    out = []
    for s in setups:
        d, sig = s["data"], s["data"].get("signal")
        p, sim = (sig["plan"], sig["sim"]) if sig else ({}, {})
        fib = {f"{r:g}": v for r, v in d["fib"]}
        rej = d.get("rejection")
        out.append({
            "Run": s["run"], "Date": s["date"], "Time (ET)": t(sig["ts"] if sig else d["disp_ts"]),
            "Instrument": s["instrument"], "Contract": s["symbol"], "Setup": s["id"],
            "Direction": s["direction"], "State": s["state"],
            "Entry model": f"{sig['model']} - {sig['model_name']}" if sig else "",
            "Other models seen": ", ".join(m for m in d["triggers"] if not sig or m != sig["model"]),
            "Bias": d["bias"], "Sweep level": d["sweep_level"]["label"],
            "Sweep level price": d["sweep_level"]["price"], "Fib 1.0 (sweep)": d["sweep_price"],
            "Fib 0.0 (displacement)": d["disp_price"],
            **{f"Fib {k}": v for k, v in fib.items() if k not in ("1", "0")},
            "Displacement score": d["displacement"]["score"] if d["displacement"] else "",
            "Rejection candle (ET)": t(rej[0]) if rej else "",
            "Rejection O/H/L/C": "/".join(f"{x:.2f}" for x in rej[1:5]) if rej else "",
            "Potential entry": sig["price"] if sig else "", "Stop": p.get("stop", ""),
            "TP1": p.get("tp1", ""), "TP2": p.get("tp2") or "", "R:R TP1": _r(p.get("rr1")),
            "R:R TP2": _r(p.get("rr2")), "Contracts": p.get("contracts", ""),
            "Risk $ per account": p.get("risk_usd", ""), "No trade reason": p.get("no_trade") or "",
            "Simulated outcome": sim.get("outcome", ""), "Simulated points": _r(sim.get("points")),
            "MFE points": _r(sim.get("mfe")), "MAE points": _r(sim.get("mae")),
            "Cancelled because": d.get("reason") or "",
            "AI verdict": (s["ai"] or {}).get("summary", ""),
        })
    return out


def _r(x):
    return "" if x is None else round(x, 2)


def trade_rows(trades: list[dict]) -> list[dict]:
    from .timeutil import et
    t = lambda x: et(x).strftime("%Y-%m-%d %H:%M:%S") if x else ""  # noqa: E731
    return [{"Date": x["date"], "Instrument": x["instrument"], "Direction": x["direction"],
             "Contracts": x["contracts"], "Accounts": x["accounts"], "Entry time (ET)":
             t(x["entry_ts"]), "Entry": x["entry"], "Stop": x["stop"], "Target": x["target"],
             "Exit time (ET)": t(x["exit_ts"]), "Exit": x["exit"], "Points": x["points"],
             "Commission per account": x["commission"], "P&L per account": x["pnl_per_account"],
             "P&L all accounts": x["pnl_total"], "Setup": x["setup_id"], "Notes": x["notes"]}
            for x in trades]


def _safe(v):
    """Spreadsheets run cells that start with these characters as formulas."""
    return "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else v


def to_csv(rows: list[dict]) -> str:
    f = io.StringIO()
    if rows:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows({k: _safe(v) for k, v in r.items()} for r in rows)
    return f.getvalue()


def to_xlsx(sheets: dict[str, list[dict]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        if not rows:
            ws.append(["No records yet"])
            continue
        head = list(rows[0])
        ws.append(head)
        for r in rows:
            ws.append([_safe(r[k]) for k in head])
        for c in ws[1]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F2937")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, k in enumerate(head, 1):
            width = max(len(str(k)), *(len(str(r[k] or "")) for r in rows[:200]))
            ws.column_dimensions[get_column_letter(i)].width = min(44, width + 2)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
