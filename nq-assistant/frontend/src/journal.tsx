import { useState } from "react";
import { api, useLoad, useView } from "./api";
import { cap, isoDay, pts, px, rr, signed, time, usd } from "./format";
import { AiBox, Checklist, PlanTable, TookTrade } from "./live";
import type { JournalRow, Kind, Summary, TradeRow } from "./types";

const money = (x: number) => signed(x, (n) => usd(n, 2)) || "$0.00";
const OUTCOME: Record<string, string> = { target: "Target hit", stop: "Stopped", time: "Closed at noon", open: "Open", pending: "Open", unverified: "Unknown, data gap", missed: "Missed" };

export function Journal() {
  const v = useView();
  const [kind, setKind] = useState<Kind | null>(null);
  const [tab, setTab] = useState<"setups" | "trades" | "sessions">("setups");
  const k = kind ?? (v?.mode === "replay" ? "REPLAY" : v?.simulated ? "SIM" : "LIVE");
  return (
    <>
      <div className="toolbar">
        <div className="seg" role="group" aria-label="Show">
          {(["setups", "trades", "sessions"] as const).map((t) => <button key={t} aria-pressed={tab === t} onClick={() => setTab(t)}>{{ setups: "Detected setups", trades: "My trades", sessions: "Sessions" }[t]}</button>)}
        </div>
        <label>From <select value={k} onChange={(e) => setKind(e.target.value as Kind)}><option value="LIVE">Live market</option><option value="SIM">Simulation</option><option value="REPLAY">Replay</option></select></label>
        <span className="gap" />
        <a className="button" href={`/api/export.csv?what=${tab === "trades" ? "trades" : "setups"}&kind=${k}`}>Export CSV</a>
        <a className="button" href={`/api/export.xlsx?kind=${k}`}>Export Excel</a>
      </div>
      {tab === "setups" ? <Setups kind={k} /> : tab === "trades" ? <Trades kind={k} /> : <Sessions kind={k} />}
    </>
  );
}

function Setups({ kind }: { kind: Kind }) {
  const { data, error, reload } = useLoad<JournalRow[]>(`setups?kind=${kind}`);
  const [open, setOpen] = useState<string | null>(null);
  if (error) return <p className="empty">{error}</p>;
  if (!data) return <p className="empty">Loading.</p>;
  if (!data.length) return <p className="empty">{kind === "LIVE" ? "No live setups yet. The first ones appear after a session with a connected data feed." : "Nothing recorded yet. Run a session from the Live page."}</p>;
  const sel = data.find((x) => x.run + x.id === open) ?? null;
  const sims = data.flatMap((x) => (x.data.signal ? [x.data.signal.sim] : []));
  const n = (o: string) => sims.filter((s) => s.outcome === o).length;
  return (
    <div className={sel ? "split" : ""}>
      <div>
        <p className="lead">{data.length} setups, {data.filter((x) => x.data.armed_ts).length} armed, {sims.length} potential entries. Followed to the end: {n("target")} reached the target, {n("stop")} hit the stop, {n("time")} were still open at noon. These are hypothetical, before costs, and separate from your own trades.</p>
        <div className="scroll"><table className="list">
          <thead><tr><th>Date</th><th>Time</th><th>Setup</th><th>Swept level</th><th>Model</th><th className="num">Entry</th><th className="num">R:R</th><th>Result</th><th className="num">Points</th></tr></thead>
          <tbody>
            {data.map((r) => {
              const s = r.data.signal, key = r.run + r.id;
              return (
                <tr key={key} aria-selected={key === open} onClick={() => setOpen(key === open ? null : key)}>
                  <td>{isoDay(r.date)}</td><td>{time(s?.ts ?? r.data.disp_ts)}</td>
                  <td><button className="link">{cap(r.direction)}</button></td><td>{r.data.sweep_level.label}</td>
                  <td>{s?.model ?? ""}</td><td className="num">{px(s?.price)}</td><td className="num">{rr(s?.plan.rr ?? null)}</td>
                  <td>{s ? OUTCOME[s.sim.outcome] ?? s.sim.outcome : r.data.reason ?? "In progress"}</td>
                  <td className="num">{s?.sim.points != null && s.sim.outcome !== "unverified" ? signed(s.sim.points) : ""}</td>
                </tr>
              );
            })}
          </tbody>
        </table></div>
      </div>
      {sel && <Detail r={sel} reload={reload} close={() => setOpen(null)} />}
    </div>
  );
}

function Detail({ r, reload, close }: { r: JournalRow; reload: () => void; close: () => void }) {
  const d = r.data, s = d.signal, v = useView();
  const [msg, setMsg] = useState("");
  return (
    <article className="detail">
      <div className="row"><h2>{cap(r.direction)} setup, {isoDay(r.date)}</h2><span className="gap" /><button onClick={close}>Close</button></div>
      {r.has_chart && <a href={`/api/setups/${r.run}/${r.id}/chart.svg`} target="_blank" title="Open full size"><img src={`/api/setups/${r.run}/${r.id}/chart.svg`} alt={`Chart of the ${r.direction} setup on ${r.date}`} /></a>}
      {d.reason && <p>Cancelled: {d.reason}.</p>}
      {s && <><h3>Model {s.model}: {s.model_name}, {time(s.ts)}</h3><PlanTable p={s.plan} />
        {s.plan.no_trade && <p className="notrade">No trade: {s.plan.no_trade}</p>}
        <p>{OUTCOME[s.sim.outcome] ?? s.sim.outcome}{s.sim.points != null && s.sim.outcome !== "unverified" && `, ${signed(s.sim.points)} points`}{s.sim.mfe != null && `. Best ${pts(s.sim.mfe)} points in favour, worst ${pts(s.sim.mae!)} against`}.</p></>}
      <h3>How it formed</h3>
      <Checklist steps={d.checklist} />
      <p>Swept {d.all_levels.join(", ")} up to {px(d.sweep_price)} at {time(d.sweep_ts)}. Bias was {d.bias.toLowerCase()}.</p>
      {d.displacement && <table className="crit"><tbody>{d.displacement.criteria.map((c) => <tr key={c.name}><th>{c.name}</th><td>{c.value}</td><td>{c.ok ? "Met" : "Not met"}</td></tr>)}</tbody></table>}
      <h3>Claude's opinion</h3>
      {r.ai ? <AiBox ai={r.ai} /> : <p className="hint">None recorded.</p>}
      <div className="row">
        {v?.run === r.run && <button onClick={() => api(`setups/${r.run}/${r.id}/analyse`, "POST").then(() => { setMsg("Review requested."); setTimeout(reload, 15000); }, (e) => setMsg(e.message))}>Ask Claude to review it</button>}
        {s && v?.run === r.run && <TookTrade st={d} />}
      </div>
      {msg && <p className="hint">{msg}</p>}
    </article>
  );
}

function Trades({ kind }: { kind: Kind }) {
  const { data, error, reload } = useLoad<TradeRow[]>(`trades?kind=${kind}`);
  const [msg, setMsg] = useState("");
  if (error) return <p className="empty">{error}</p>;
  if (!data) return <p className="empty">Loading.</p>;
  const done = data.filter((t) => t.pnl_per_account != null), wins = done.filter((t) => t.pnl_per_account! > 0);
  const act = (p: Promise<unknown>) => p.then(() => { setMsg(""); reload(); }, (e) => setMsg(e.message));
  return (
    <>
      <p className="lead">{done.length
        ? `${done.length} closed ${done.length === 1 ? "trade" : "trades"}, ${wins.length} ${wins.length === 1 ? "winner" : "winners"}, ${money(done.reduce((a, t) => a + t.pnl_per_account!, 0))} per account after commission.`
        : "Only trades you log yourself appear here. An alert never counts as a trade."}</p>
      {msg && <p className="low">{msg}</p>}
      <NewTrade onSave={(b) => act(api("trades", "POST", b))} />
      {!!data.length && <div className="scroll"><table className="list">
        <thead><tr><th>Date</th><th>Time</th><th>Side</th><th className="num">Size</th><th className="num">Entry</th><th className="num">Stop</th><th className="num">Exit</th><th className="num">Points</th><th className="num">Per account</th><th className="num">All accounts</th><th>Notes</th><th /></tr></thead>
        <tbody>{data.map((t) => (
          <tr key={t.n}>
            <td>{isoDay(t.date)}</td><td>{time(t.entry_ts)}</td><td>{cap(t.direction)}</td>
            <td className="num">{t.contracts} {t.instrument}{t.accounts > 1 && ` × ${t.accounts}`}</td>
            <td className="num">{px(t.entry)}</td><td className="num">{px(t.stop)}</td>
            <td className="num">{t.exit != null ? px(t.exit)
              : <form className="exit" onSubmit={(e) => { e.preventDefault(); act(api(`trades/${t.n}`, "PATCH", { exit: +new FormData(e.currentTarget).get("exit")! })); }}>
                <input name="exit" type="number" step={0.25} required aria-label="Exit price" placeholder="Exit price" /><button>Save</button></form>}</td>
            <td className="num">{t.points != null ? signed(t.points) || "0" : ""}</td>
            <td className="num">{t.pnl_per_account != null ? money(t.pnl_per_account) : ""}</td>
            <td className="num">{t.pnl_total != null ? money(t.pnl_total) : ""}</td>
            <td><input className="notes" aria-label="Notes" defaultValue={t.notes} onBlur={(e) => e.target.value !== t.notes && act(api(`trades/${t.n}`, "PATCH", { notes: e.target.value }))} /></td>
            <td><button onClick={() => confirm("Delete this trade from the journal?") && act(api(`trades/${t.n}`, "DELETE"))}>Delete</button></td>
          </tr>))}</tbody>
      </table></div>}
    </>
  );
}

function NewTrade({ onSave }: { onSave: (b: object) => void }) {
  const [open, setOpen] = useState(false);
  if (!open) return <p><button onClick={() => setOpen(true)}>Log a trade</button></p>;
  return (
    <form className="inline wide" onSubmit={(e) => {
      e.preventDefault();
      const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
      onSave({ direction: f.direction, contracts: +f.contracts, entry: +f.entry, stop: +f.stop || null, target: +f.target || null, notes: f.notes });
      setOpen(false);
    }}>
      <label>Side<select name="direction"><option value="long">Long</option><option value="short">Short</option></select></label>
      <label>Contracts<input name="contracts" type="number" min={1} defaultValue={1} required /></label>
      {["entry", "stop", "target"].map((n) => <label key={n}>{cap(n)}<input name={n} type="number" step={0.25} min={0} required={n === "entry"} /></label>)}
      <label>Notes<input name="notes" /></label>
      <button className="primary">Save trade</button>
    </form>
  );
}

function Sessions({ kind }: { kind: Kind }) {
  const { data, error } = useLoad<(Summary & { run: string; date: string })[]>(`sessions?kind=${kind}`);
  if (error) return <p className="empty">{error}</p>;
  if (!data?.length) return <p className="empty">{data ? "A summary is saved here at the end of every session." : "Loading."}</p>;
  return (
    <div className="scroll"><table className="list">
      <thead><tr><th>Date</th><th className="num">Setups</th><th className="num">Armed</th><th className="num">Entries</th><th className="num">Hypothetical points</th><th className="num">My trades</th><th className="num">My result</th><th className="num">Alerts held back</th><th className="num">Data problems</th><th className="num">Typical delay</th></tr></thead>
      <tbody>{data.map((s) => <tr key={s.run + s.date}><td>{isoDay(s.date)}</td><td className="num">{s.setups}</td><td className="num">{s.armed}</td><td className="num">{s.entries}</td><td className="num">{signed(s.sim_points) || "0"}</td><td className="num">{s.trades}</td><td className="num">{money(s.pnl)}</td><td className="num">{s.suppressed}</td><td className="num">{s.data_incidents}</td><td className="num">{s.median_latency_ms != null ? `${Math.round(s.median_latency_ms)} ms` : ""}</td></tr>)}</tbody>
    </table></div>
  );
}
