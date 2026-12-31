import { useEffect, useState, type ReactNode } from "react";
import { api, useLoad } from "./api";
import { cap, usd } from "./format";

type Section = Record<string, any>;
type Values = Record<string, Section>;
interface Payload {
  settings: Values; secrets: Record<string, boolean>; schema: any; replays: string[];
  ai_prices: Record<string, [number, number]>; data_dir: string;
}
/** [key, label, help?, choices?]. Limits and types come from the app's own schema. */
type Field = [key: string, label: string, help?: string, choices?: Record<string, string>];
type Group = { title: string; section: string; intro?: string; fields: Field[]; more?: Field[]; more_title?: string };

const GROUPS: Group[] = [
  { title: "Risk", section: "risk", intro: "Limits are per account. The size is always rounded down. If one contract is over the limit, the alert says No trade.", fields: [
    ["instrument", "Instrument", "MNQ is $2 per point, NQ is $20 per point.", { MNQ: "MNQ", NQ: "NQ" }],
    ["max_risk_per_trade", "Most to risk per trade, $"], ["max_daily_loss", "Daily loss limit, $"],
    ["max_trades_per_day", "Trades per day"], ["max_contracts", "Contracts per trade"], ["accounts", "Copy-traded accounts"],
    ["min_rr", "Minimum reward-to-risk", "1.5 means 1:1.5."],
    ["rr_target", "Measure it to", "An entry at 0.5 with the target at 0.0 can never exceed 1:1. TP2 is the next opposing liquidity beyond it, when there is one nearby.", { tp2: "TP2, else TP1", tp1: "TP1 only" }],
    ["stop_mode", "Stop goes beyond", undefined, { sweep: "The sweep extreme", structure: "The pullback extreme" }],
    ["stop_buffer", "Stop buffer, points"], ["max_tp2_extension", "Furthest TP2, in legs past TP1"], ["commission_per_side", "Commission per side, $"]] },
  { title: "Entry models", section: "strategy", fields: [
    ["model_a", "Model A: next-candle retest", "The candle right after the rejection comes back to the entry level."],
    ["model_b", "Model B: delayed retest", "Any later candle within the wait below."],
    ["model_c", "Model C: re-cross inside a candle", "Price goes into the zone and trades back out through equilibrium. Needs trade-by-trade data."],
    ["retest_max_bars", "Wait for a retest, candles"], ["entry_fib", "Retest must reach", "0.5 is equilibrium. 0.6025 is deeper and gives better reward-to-risk but fewer entries."],
    ["low_rr_action", "If reward-to-risk is too low", undefined, { wait: "Wait for a better price", warn: "Alert with a warning", cancel: "Cancel the setup" }]] },
  { title: "Detection", section: "strategy", fields: [
    ["displacement_sensitivity", "Displacement sensitivity", "How large a move must be against recent volatility: 3×, 2× or 1.5× the average range.", { low: "Low, 3×", normal: "Normal, 2×", high: "High, 1.5×", custom: "Custom" }],
    ["disp_min_points", "Smallest displacement, points", "0 is off. Raise it to ignore small swings in a tight range."],
    ["bias_filter", "Directional bias filter", undefined, { off: "Ignore bias", not_against: "Block setups against it", strict: "Only setups with it" }]],
    more: [["disp_leg_atr", "Custom: move, × average range"], ["disp_body_mult", "Custom: largest body, × average body"], ["disp_body_ratio", "Body share of that candle"], ["disp_efficiency", "Directness of the move"], ["disp_consecutive", "Candles in a row"], ["disp_min_score", "Criteria needed out of 5"], ["disp_max_bars", "Candles allowed from the sweep"], ["atr_period", "Average range period"],
      ["use_prev_day", "Previous day high and low"], ["use_asia", "Asia high and low"], ["use_london", "London high and low"], ["use_premarket", "Premarket high and low"], ["use_swings", "Swing highs and lows"], ["use_equal_levels", "Equal highs and lows"],
      ["equal_level_tolerance", "Equal means within, points"], ["liquidity_swing_strength", "Liquidity swing, candles each side"], ["structure_swing_strength", "Structure swing, candles each side"], ["sweep_min_ticks", "Sweep must pass the level by, ticks"], ["sweep_reclaim_bars", "Must close back inside within, candles"],
      ["fib_equilibrium", "Equilibrium"], ["fib_zone_top", "Deep end of the zone"], ["model_c_exit_ticks", "Model C: extra ticks beyond equilibrium"], ["cancel_on_close_beyond_zone", "Cancel on a close beyond the zone"], ["cancel_on_target_before_entry", "Cancel if the target is reached first"], ["setup_max_age_bars", "Drop a setup after, candles"]] },
  { title: "Session", section: "session", intro: "All times are US Eastern. Daylight saving is handled for you.", fields: [
    ["app_start", "Connect and mark levels at"], ["signal_start", "Signals start"], ["signal_end", "Signals end"]],
    more: [["sim_exit_time", "Stop following hypothetical trades"], ["asia_start", "Asia start"], ["asia_end", "Asia end"], ["london_start", "London start"], ["london_end", "London end"], ["premarket_start", "Premarket start"], ["premarket_end", "Premarket end"], ["prev_day_basis", "Previous day", undefined, { globex: "Full session, 6 PM to 5 PM", rth: "Cash hours, 9:30 AM to 4:15 PM" }]] },
  { title: "Alerts", more_title: "alert", section: "notify", fields: [
    ["desktop", "Windows notifications"], ["sound", "Sounds"], ["discord", "Discord"], ["phone", "Phone, through the ntfy app"],
    ["notify_developing", "When a setup develops"], ["notify_armed", "When a setup is armed"], ["notify_entry", "On a potential entry"], ["notify_invalidated", "When a setup is cancelled"]],
    more: [["max_event_age_s", "Never send alerts older than, seconds"], ["ntfy_server", "ntfy server"]] },
  { title: "Market data", section: "data", fields: [
    ["provider", "Source", undefined, { simulation: "Simulation (invented prices)", replay: "Replay a recorded session", databento: "Databento (live)", ninjatrader: "NinjaTrader on this PC (live)" }]],
    more: [["stale_after_s", "Suspend after no trades for, seconds"], ["max_latency_s", "Suspend when prices are late by, seconds"], ["symbol_override", "Contract", "Blank follows the front month."], ["save_ticks", "Keep recorded trades for replay and backtests"], ["ninjatrader_port", "NinjaTrader bridge port"], ["bar_close_grace_ms", "Wait for late trades at a candle close, ms"]] },
  { title: "Economic calendar", section: "news", fields: [["enabled", "Warn before high-impact US news", "Read from the Forex Factory weekly calendar."]] },
  { title: "AI review", section: "ai", intro: "Optional. When a setup arms, Claude is sent its numbers and recent candles and writes an opinion. Alerts never wait for it.", fields: [
    ["enabled", "Ask Claude to review armed setups"]], more: [["max_calls_per_day", "Reviews per day at most"], ["timeout_s", "Give up after, seconds"]] },
];
const SECRETS: Record<string, [string, string, string]> = {
  databento_api_key: ["data", "Databento API key", "From the API keys page of your Databento account. It cannot place trades."],
  discord_webhook: ["notify", "Discord webhook URL", "In Discord: channel settings, Integrations, Webhooks."],
  ntfy_topic: ["notify", "ntfy topic", "Pick a long, hard-to-guess name and subscribe to it in the ntfy app. Anyone who knows it can read your alerts."],
  anthropic_api_key: ["ai", "Anthropic API key", "From the Claude Console. Billed to you per review."],
};
const REVIEW = [5000, 2500];      // rough tokens in and out for one review

function Secret({ name, saved, onSaved }: { name: string; saved: boolean; onSaved: () => void }) {
  const [, label, help] = SECRETS[name];
  const [v, setV] = useState(""), [msg, setMsg] = useState("");
  const put = (value: string) => api(`secrets/${name}`, "PUT", { value }).then(() => { setV(""); setMsg(value ? "Saved." : "Removed."); onSaved(); }, (e) => setMsg(e.message));
  return (
    <div className="field secret">
      <label htmlFor={name}>{label}</label>
      <div className="row">
        <input id={name} type="password" autoComplete="off" value={v} placeholder={saved ? "Saved in Windows Credential Manager" : "Not set"} onChange={(e) => setV(e.target.value)} />
        <button type="button" disabled={!v} onClick={() => put(v)}>Save</button>
        {saved && <button type="button" onClick={() => put("")}>Remove</button>}
      </div>
      <small>{msg || help}</small>
    </div>
  );
}

function Input({ f: [key, label, help, choices], spec, value, set }: { f: Field; spec: any; value: any; set: (v: any) => void }) {
  let input: ReactNode;
  if (choices) input = <select value={value} onChange={(e) => set(e.target.value)}>{Object.entries(choices).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>;
  else if (typeof value === "boolean") return <label className="field check"><input type="checkbox" checked={value} onChange={(e) => set(e.target.checked)} /><span>{label}{help && <small>{help}</small>}</span></label>;
  else if (spec.type === "integer" || spec.type === "number")
    input = <input type="number" step={spec.type === "integer" ? 1 : "any"} min={spec.minimum ?? spec.exclusiveMinimum} max={spec.maximum} value={value} onChange={(e) => set(e.target.value === "" ? "" : +e.target.value)} />;
  else input = <input type={spec.pattern ? "time" : "text"} value={value} onChange={(e) => set(e.target.value)} />;
  return <label className="field" data-key={key}><span>{label}</span>{input}{help && <small>{help}</small>}</label>;
}

export function SettingsPage() {
  const { data, error, reload } = useLoad<Payload>("settings");
  const [v, setV] = useState<Values | null>(null);
  const [msg, setMsg] = useState<[string, string]>(["", ""]);
  useEffect(() => { if (data && !v) setV(structuredClone(data.settings)); }, [data, v]);
  if (error) return <p className="empty">{error}</p>;
  if (!data || !v) return <p className="empty">Loading.</p>;
  const dirty = JSON.stringify(v) !== JSON.stringify(data.settings);
  const set = (s: string, k: string, x: any) => { setMsg(["", ""]); setV({ ...v, [s]: { ...v[s], [k]: x } }); };
  const save = async () => {
    try {
      const r = await api("settings", "PUT", v);
      setMsg(["ok", `Saved.${r.restarted_feed ? " Detection restarted with the new settings." : ""}${r.needs_app_restart ? " Restart the app to use the new port." : ""}`]);
      reload();
    } catch (e) { setMsg(["low", (e as Error).message]); }
  };
  const field = (g: Group) => (f: Field) => {
    const def = data.schema.$defs[data.schema.properties[g.section].$ref?.split("/").at(-1) ?? `${cap(g.section)}Cfg`];
    return <Input key={f[0]} f={f} spec={def.properties[f[0]]} value={v[g.section][f[0]]} set={(x) => set(g.section, f[0], x)} />;
  };
  const provider = v.data.provider, price = data.ai_prices[v.ai.model];
  return (
    <form onSubmit={(e) => { e.preventDefault(); save(); }}>
      {GROUPS.map((g) => (
        <section key={g.title}>
          <h2>{g.title}</h2>
          {g.intro && <p>{g.intro}</p>}
          <div className="fields">
            {g.fields.map(field(g))}
            {g.section === "data" && provider === "simulation" && [
              <Input key="s" f={["sim_scenario", "Scenario", undefined, { short: "Short setup", long: "Long setup", mixed: "Short, failed setup, long", choppy: "Choppy range" }]} spec={{}} value={v.data.sim_scenario} set={(x) => set("data", "sim_scenario", x)} />,
              <Input key="p" f={["sim_speed", "Speed, × real time", "10 plays a 90-minute session in 9 minutes."]} spec={{ type: "number", minimum: 0.1, maximum: 1000 }} value={v.data.sim_speed} set={(x) => set("data", "sim_speed", x)} />]}
            {g.section === "data" && provider === "replay" && (data.replays.length ? [
              <Input key="r" f={["replay_file", "Session", undefined, Object.fromEntries([["", "Choose a session"], ...data.replays.map((x) => [x, x])])]} spec={{}} value={v.data.replay_file} set={(x) => set("data", "replay_file", x)} />,
              <Input key="p" f={["replay_speed", "Speed, × real time"]} spec={{ type: "number", minimum: 0.1, maximum: 1000 }} value={v.data.replay_speed} set={(x) => set("data", "replay_speed", x)} />] : <p>Nothing recorded yet. Sessions are saved while a live source is connected.</p>)}
            {g.section === "ai" && <label className="field"><span>Model</span><select value={v.ai.model} onChange={(e) => set("ai", "model", e.target.value)}>{Object.keys(data.ai_prices).map((m) => <option key={m}>{m}</option>)}</select>
              {price && <small>Roughly {usd((REVIEW[0] * price[0] + REVIEW[1] * price[1]) / 1e6, 3)} per review, so about {usd((REVIEW[0] * price[0] + REVIEW[1] * price[1]) / 1e6 * 3 * 21, 2)} a month at three setups a day.</small>}</label>}
          </div>
          {Object.keys(SECRETS).filter((s) => SECRETS[s][0] === g.section).map((s) => <Secret key={s} name={s} saved={data.secrets[s]} onSaved={reload} />)}
          {g.section === "notify" && <Test />}
          {g.more && <details><summary>More {(g.more_title ?? g.title).toLowerCase()} settings</summary><div className="fields">{g.more.map(field(g))}</div></details>}
        </section>))}
      <p className="hint">Journal, recordings and logs are kept in {data.data_dir}</p>
      <div className="savebar">
        <button className="primary" disabled={!dirty}>Save changes</button>
        <button type="button" disabled={!dirty} onClick={() => setV(structuredClone(data.settings))}>Undo changes</button>
        <p className={msg[0]} role="status">{msg[1]}</p>
      </div>
    </form>
  );
}

function Test() {
  const [msg, setMsg] = useState("");
  const go = async (stage: string) => {
    setMsg("Sending.");
    try {
      const r = await api("test-notification", "POST", { stage });
      const all = Object.entries(r.channels as Record<string, string>);
      setMsg(all.length ? all.map(([c, s]) => `${cap(c)}: ${s === "ok" ? "sent" : s}`).join(". ") + "." : "Every channel is off.");
    } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <div className="field"><span>Try an alert</span>
      <div className="row">{[["developing", "Developing"], ["armed", "Armed"], ["entry", "Entry"], ["invalidated", "Cancelled"]].map(([s, l]) => <button type="button" key={s} onClick={() => go(s)}>{l}</button>)}</div>
      <small role="status">{msg || "Uses the saved settings."}</small></div>
  );
}
