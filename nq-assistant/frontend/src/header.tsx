import { useView } from "./api";
import { cap, day, minute, px, span, time } from "./format";
import type { Track, View } from "./types";

const STATES: Record<string, [string, string]> = {
  live: ["ok", "Live"], "catching up": ["watch", "Catching up"], connecting: ["watch", "Connecting"],
  stale: ["bad", "No new trades"], delayed: ["bad", "Delayed"], disconnected: ["bad", "Disconnected"],
  error: ["bad", "Data error"], finished: ["idle", "Finished"], off: ["idle", "Off"],
};

export function Header() {
  const v = useView();
  if (!v) return <header><p className="symbol">NQ Assistant</p></header>;
  const [tone, label] = STATES[v.feed.state] ?? ["idle", cap(v.feed.state)];
  const ms = v.feed.latency_ms;
  return (
    <header>
      <div className="symbol">
        <span>{v.symbol}</span>
        <strong>{px(v.price) || "No price yet"}</strong>
      </div>
      <Ruler v={v} />
      <div className="feed" title={v.feed.detail}>
        <span className={`state ${tone}`}><i aria-hidden />{v.simulated && tone === "ok" ? "Simulated" : label}</span>
        <small>{ms != null && tone !== "idle" && !v.simulated ? `${Math.round(ms)} ms behind the exchange` : v.feed.detail || " "}</small>
      </div>
      <div className="clock">
        <time>{time(v.now)}</time>
        <small>{day(v.now)}, Eastern</small>
      </div>
    </header>
  );
}

function phaseText(v: View) {
  const left = span(v.phase.ends - v.now);
  switch (v.phase.name) {
    case "session": return `Session open, ${left} left`;
    case "premarket": return `Signals start in ${left}`;
    case "waiting": return `Monitoring starts in ${left}`;
    case "closed": return `${v.phase.why}. Next session ${day(v.phase.ends)}`;
    default: return `Session over. Next session ${day(v.phase.ends)}`;
  }
}

/** The trading window as a ruler, with every setup placed at its real minutes. */
function Ruler({ v }: { v: View }) {
  const [a, b] = v.window;
  if (a == null || b == null) return <div className="ruler"><p>{phaseText(v)}</p></div>;
  const pos = (t: number) => Math.min(100, Math.max(0, ((t - a) / (b - a)) * 100));
  const ticks: number[] = [];
  for (let t = Math.ceil(a / 900) * 900; t <= b; t += 900) ticks.push(t);
  const inside = v.now >= a && v.now <= b;
  return (
    <div className="ruler">
      <p>{phaseText(v)}</p>
      <div className="rule" role="img" aria-label={`${v.track.length} setups so far in this session`}>
        <div className="past" style={{ width: `${pos(v.now)}%` }} />
        {ticks.map((t) => <span key={t} className="tick" style={{ left: `${pos(t)}%` }}>{minute(t).replace(" AM", "").replace(" PM", "")}</span>)}
        {v.track.map((x) => <Mark key={x.id} x={x} pos={pos} now={v.now} />)}
        {inside && <div className="now" style={{ left: `${pos(v.now)}%` }} />}
      </div>
    </div>
  );
}

function Mark({ x, pos, now }: { x: Track; pos: (t: number) => number; now: number }) {
  const open = ["fib", "armed"].includes(x.state);
  const end = x.entry ?? x.end ?? now;
  const what = x.entry ? "entry" : open ? x.state === "armed" ? "armed" : "developing" : "cancelled";
  return (
    <div className={`mark ${x.direction} ${what}`} style={{ left: `${pos(x.sweep)}%`, width: `${Math.max(0.4, pos(end) - pos(x.sweep))}%` }}
      title={`${cap(x.direction)} setup, swept ${time(x.sweep)}${x.armed ? `, armed ${time(x.armed)}` : ""}${x.entry ? `, potential entry ${time(x.entry)}` : what === "cancelled" ? ", cancelled" : ""}`}>
      {x.entry && <i aria-hidden />}
    </div>
  );
}
