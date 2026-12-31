import { useState } from "react";
import { api, useNotes, useView } from "./api";
import { Chart } from "./chart";
import { cap, minute, pts, px, rr, signed, span, time, usd } from "./format";
import type { Ai, Note, Plan, Setup, Step, View } from "./types";

const ICON = { done: "M5 12.5l4.5 4.5L19 7.5", failed: "M7 7l10 10M17 7L7 17", developing: "M12 7v5l3.5 2", pending: "" };

export function Checklist({ steps }: { steps: Step[] }) {
  return (
    <ol className="steps">
      {steps.map((s) => (
        <li key={s.label} className={s.state}>
          <svg viewBox="0 0 24 24" aria-hidden><circle cx="12" cy="12" r="10" /><path d={ICON[s.state]} /></svg>
          <span>{s.label}</span>
          <span className="hidden">{{ done: "confirmed", developing: "in progress", failed: "failed", pending: "not yet" }[s.state]}</span>
        </li>
      ))}
    </ol>
  );
}

function headline(v: View): [tone: string, title: string, text: string] {
  const st = v.setup, eq = st && px(st.equilibrium);
  if (["stale", "delayed", "disconnected", "error"].includes(v.feed.state))
    return ["bad", "Signals suspended", `${v.feed.detail}. Do not rely on this chart until prices are live again.`];
  if (["connecting", "catching up"].includes(v.feed.state)) return ["idle", "Getting ready", "Loading today's trades. Signals start once prices are current."];
  if (v.feed.state === "off") return ["idle", "Not monitoring", v.phase.why ? `${v.phase.why}.` : "The app connects by itself at 9:00 AM Eastern on trading days."];
  if (st && st.state === "signaled" && v.now - st.signal!.ts < 900) {
    const t = st.signal!, open = t.sim.outcome === "open" || t.sim.outcome === "pending";
    if (t.plan.no_trade) return ["bad", "No trade", `${cap(st.direction)} entry seen at ${time(t.ts)}, but: ${t.plan.no_trade}.`];
    return [open ? "entry" : "idle", `Potential ${st.direction} entry`,
      `Model ${t.model} at ${px(t.price)}, ${time(t.ts)}. ${open ? "Review the chart before you act." : `Price has since reached the ${t.sim.outcome === "target" ? "target" : "exit"}.`}`];
  }
  if (st?.state === "armed") return ["watch", `${cap(st.direction)} setup armed`, `Rejection confirmed. Waiting for price to come back to ${eq}.`];
  if (st?.state === "fib") return ["watch", `${cap(st.direction)} setup developing`, st.touched_ts ? "Price reached the entry zone. Waiting for a rejection candle." : `Waiting for price to pull back to ${eq}.`];
  if (st && ["invalidated", "expired"].includes(st.state) && v.now - (st.end_ts ?? 0) < 180) return ["idle", `${cap(st.direction)} setup cancelled`, `${st.reason}.`];
  if (v.phase.name === "premarket") return ["idle", "Marking levels", "Signals start at the open."];
  if (v.phase.name === "after" || v.feed.state === "finished") return ["idle", "Session over", "The summary is below and in the journal."];
  return ["idle", "Watching for a sweep", "No setup right now."];
}

export function PlanTable({ p }: { p: Plan }) {
  const rows: [string, string, string, string, string][] = [
    ["Stop", px(p.stop), `${pts(p.risk_pts)} pts`, p.contracts ? usd(p.risk_usd) : usd(p.one_lot_risk_usd), "down"],
    ["TP1", px(p.tp1), rr(p.rr1), p.contracts ? usd(p.reward1_usd) : "", "up"]];
  if (p.tp2 != null) rows.push(["TP2", px(p.tp2), rr(p.rr2), p.contracts ? usd(p.reward2_usd!) : "", "up"]);
  return (
    <table className="plan">
      <tbody>
        <tr className="entryrow"><th>Entry</th><td>{px(p.entry)}</td><td /><td /></tr>
        {rows.map(([k, a, b, c, tone]) => <tr key={k} className={tone}><th>{k}</th><td>{a}</td><td>{b}</td><td>{c}</td></tr>)}
      </tbody>
    </table>
  );
}

function PlanBox({ v, st }: { v: View; st: Setup }) {
  const p = st.signal?.plan ?? v.preview;
  if (!p) return null;
  return (
    <section>
      <h2>{st.signal ? "Trade plan" : `If price reaches ${px(p.entry)}`}</h2>
      <PlanTable p={p} />
      {p.no_trade ? <p className="notrade">No trade: {p.no_trade}</p>
        : <p className="size"><strong>{p.contracts} {v.instrument}</strong>{p.accounts > 1 ? ` on each of ${p.accounts} accounts, ${usd(p.total_risk_usd)} at risk in total` : ` risks ${usd(p.risk_usd)}`}</p>}
      {!p.rr_ok && <p className="low">{rr(p.rr)} is below your 1:{v.min_rr} minimum.{!st.signal && " A deeper entry in the zone improves it."}</p>}
      {p.tp2 != null && <p className="hint">TP2 level: {p.tp2_label!.toLowerCase()}.</p>}
    </section>
  );
}

export function TookTrade({ st, onDone }: { st: Setup; onDone?: () => void }) {
  const p = st.signal!.plan;
  const [open, setOpen] = useState(false), [msg, setMsg] = useState("");
  if (msg) return <p className="hint">{msg}</p>;
  if (!open) return <button onClick={() => setOpen(true)}>Log this trade</button>;
  return (
    <form className="inline" onSubmit={async (e) => {
      e.preventDefault();
      const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
      try {
        await api("trades", "POST", { setup_id: st.id, direction: st.direction, contracts: +f.contracts, entry: +f.entry, stop: +f.stop || null, target: +f.target || null });
        setMsg("Trade logged. Add the exit in the journal."); onDone?.();
      } catch (x) { setMsg((x as Error).message); }
    }}>
      <p className="hint">Enter what you actually filled.</p>
      {([["contracts", "Contracts", Math.max(1, p.contracts), 1], ["entry", "Entry", p.entry, 0.25], ["stop", "Stop", p.stop, 0.25], ["target", "Target", p.target, 0.25]] as const)
        .map(([n, l, d, s]) => <label key={n}>{l}<input name={n} type="number" step={s} min={0} defaultValue={d} required={n === "entry" || n === "contracts"} /></label>)}
      <button className="primary">Save trade</button>
    </form>
  );
}

export function AiBox({ ai }: { ai: Ai }) {
  if (ai.pending) return <p className="hint">Claude is reviewing this setup.</p>;
  if (ai.error) return <p className="hint">No AI review: {ai.error}.</p>;
  return (
    <div className="ai">
      <p><strong>{cap(ai.opinion!)}</strong>. {ai.summary}</p>
      {!!ai.reasons_to_avoid?.length && <><h3>Reasons to avoid it</h3><ul>{ai.reasons_to_avoid.map((x) => <li key={x}>{x}</li>)}</ul></>}
      <dl>{ai.aspects?.map((a) => <div key={a.name}><dt>{cap(a.name.replaceAll("_", " "))}: {a.rating}</dt><dd>{a.why}</dd></div>)}</dl>
      <p className="hint">An opinion from {ai.model}{ai.cost_usd != null && `, ${usd(ai.cost_usd, 3)}`}. It cannot create or block an alert.</p>
    </div>
  );
}

function Bias({ v }: { v: View }) {
  const pick = (value: string | null) => api("bias", "POST", { value });
  return (
    <section>
      <h2>Directional bias</h2>
      <div className="seg" role="group" aria-label="Directional bias">
        {[null, "Bullish", "Neutral", "Bearish"].map((b) => (
          <button key={b ?? "auto"} aria-pressed={v.bias.manual === b} onClick={() => pick(b)}>{b ?? "Auto"}</button>
        ))}
      </div>
      <p className="biasnow">{v.bias.manual ? `You set ${v.bias.value.toLowerCase()}.` : <><strong>{v.bias.value}</strong> from 1-minute structure</>}</p>
      <ul className="parts">{v.bias.parts.map((p) => <li key={p.name}><span>{p.name}</span><span>{p.text}</span><b className={p.value > 0 ? "up" : p.value < 0 ? "down" : ""}>{signed(p.value) || "0"}</b></li>)}</ul>
    </section>
  );
}

function News({ v }: { v: View }) {
  if (v.news.status === "off") return null;
  return (
    <section>
      <h2>High-impact news</h2>
      {v.news.status === "unavailable" ? <p className="low">The calendar could not be loaded. Check the news yourself today.</p>
        : v.news.events.length === 0 ? <p className="hint">Nothing else on this week's calendar.</p>
        : <ul className="news">{v.news.events.slice(0, 4).map((e) => <li key={e.title + e.ts} className={e.ts - v.now < 900 && e.ts > v.now - 300 ? "soon" : ""}><time>{minute(e.ts)}</time><span>{e.title}</span><small>{e.ts > v.now ? `in ${span(e.ts - v.now)}` : "released"}</small></li>)}</ul>}
    </section>
  );
}

function Alerts({ notes, run }: { notes: Note[]; run: string }) {
  const own = notes.filter((n) => n.run === run);
  return (
    <section className="alerts">
      <h2>Alerts</h2>
      {own.length === 0 && <p className="hint">Alerts from this session appear here.</p>}
      <ul>
        {own.map((n) => {
          const off = n.status !== "sent", failed = Object.entries(n.channels).filter(([, s]) => s !== "ok");
          return (
            <li key={n.n} className={`${n.stage} ${off ? "off" : ""}`}>
              <details>
                <summary><time>{time(n.ts)}</time><span>{cap(n.title.replace(/^\[\w+\] /, "").replace(/^\w+ \| /, "").toLowerCase())}</span></summary>
                <p>{n.body}</p>
                {off && <p className="hint">Not sent: {n.status.replace("suppressed: ", "")}</p>}
                {failed.map(([c, s]) => <p key={c} className="low">{cap(c)} {s}</p>)}
              </details>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function SimTools({ v }: { v: View }) {
  const [busy, setBusy] = useState(false);
  if (!v.simulated) return null;
  return (
    <section>
      <h2>Simulation</h2>
      <div className="row">
        <button onClick={() => api("connect", "POST")}>Start a new session</button>
        <button disabled={busy || v.feed.state !== "live"} onClick={async () => { setBusy(true); await api("simulate-outage", "POST", { seconds: 8 }).catch(() => {}); setTimeout(() => setBusy(false), 8000); }}>Cut the data for 8 seconds</button>
      </div>
    </section>
  );
}

export function LivePage() {
  const v = useView(), notes = useNotes();
  if (!v) return <p className="empty">Connecting to the app.</p>;
  const [tone, title, text] = headline(v);
  const st = v.setup, recent = st && (st.state !== "invalidated" && st.state !== "expired" || v.now - (st.end_ts ?? 0) < 180) ? st : null;
  const bad = Object.entries(v.channels);
  return (
    <>
      <div className="stage">
        {v.feed.clock_warning && <p className="banner bad">Your computer's clock is behind the exchange. Sync it in Windows' date and time settings, or late prices may look current.</p>}
        {bad.length > 0 && <p className="banner bad">Some alerts are not reaching you: {bad.map(([c, e]) => `${c} (${e.replace("failed: ", "")})`).join(", ")}.</p>}
        <Chart />
      </div>
      <aside>
        <section className={`headline ${tone}`} aria-live="assertive"><h1>{title}</h1><p>{text}</p></section>
        <section><Checklist steps={v.checklist} /></section>
        {recent && <PlanBox v={v} st={recent} />}
        {recent?.signal && !recent.signal.plan.no_trade && <section><TookTrade key={recent.id} st={recent} /></section>}
        {v.ai && <section><h2>Claude's opinion</h2><AiBox ai={v.ai} /></section>}
        {v.summary && <section><h2>Session summary</h2><p>{v.summary.setups} setups, {v.summary.armed} armed, {v.summary.entries} potential entries. {v.summary.trades} trades logged, {signed(v.summary.pnl, (x) => usd(x, 2))} per account.</p></section>}
        <Alerts notes={notes} run={v.run} />
        <Bias v={v} />
        <section>
          <h2>Today, per account</h2>
          <p>{v.day.trades} of {v.day.max_trades} trades, {signed(v.day.realized, (x) => usd(x, 2)) || "$0.00"} of a {usd(v.day.max_loss)} loss limit.</p>
        </section>
        <News v={v} />
        <SimTools v={v} />
      </aside>
    </>
  );
}
