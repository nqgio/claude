import { AreaSeries, createChart, type Time } from "lightweight-charts";
import { useEffect, useRef, useState } from "react";
import { useLoad } from "./api";
import { C } from "./chart";
import { cap, isoDay, signed, usd } from "./format";

interface Stats {
  trades: number; win_rate?: number; profit_factor?: number | null; expectancy?: number; expectancy_r?: number;
  ci_low?: number; ci_high?: number; max_drawdown?: number; max_losing_streak?: number; avg_win?: number; avg_loss?: number;
  avg_minutes?: number; net?: number; verdict?: string; name?: string; group?: string; ambiguous?: number; from?: string;
}
interface Report {
  name: string; created: string; synthetic: boolean; instrument: string; from: string; to: string; sessions: number;
  tick_sessions: number; bar_sessions: number; costs: { slip_points: number; delay_s: number; commission_per_side: number };
  overall: Stats & { setups: number; armed: number; signals: number; missed: number; skipped: number; too_big: number; ambiguous: number; ambiguous_worst_net: number };
  in_sample: Stats; out_of_sample: Stats; breakdowns: Record<string, Record<string, Stats>>; equity: [string, number][];
  variants: Stats[]; walk_forward: { error?: string; tuned_out_of_sample?: Stats; yours_same_period?: Stats; folds?: { train_end: string; test_from: string; test_to: string; chosen: string; test_trades: number; test_expectancy_r: number | null; yours_expectancy_r: number | null }[] };
}
const r2 = (x: number | null | undefined) => (x == null ? "" : `${signed(x, (n) => n.toFixed(2)) || "0.00"} R`);

function Table({ rows, first }: { rows: [string, Stats][]; first: string }) {
  return (
    <div className="scroll"><table className="list">
      <thead><tr><th>{first}</th><th className="num">Trades</th><th className="num">Win rate</th><th className="num">Profit factor</th><th className="num">Average</th><th className="num">Average $</th><th className="num">95% range of average $</th><th className="num">Max drawdown</th><th className="num">Losing streak</th><th>Reading</th></tr></thead>
      <tbody>{rows.map(([k, s]) => <tr key={k}><th>{k}</th><td className="num">{s.trades}</td>{s.trades ? <>
        <td className="num">{Math.round(s.win_rate! * 100)}%</td><td className="num">{s.profit_factor?.toFixed(2) ?? "No losses"}</td>
        <td className="num">{r2(s.expectancy_r)}</td><td className="num">{signed(s.expectancy!, (n) => usd(n, 2)) || "$0.00"}</td>
        <td className="num">{signed(s.ci_low!, usd) || "$0"} to {signed(s.ci_high!, usd) || "$0"}</td><td className="num">{usd(s.max_drawdown!)}</td><td className="num">{s.max_losing_streak}</td></> : <td colSpan={7} />}
        <td>{s.verdict ?? ""}</td></tr>)}</tbody>
    </table></div>
  );
}

function Equity({ data }: { data: [string, number][] }) {
  const box = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<string>("");
  useEffect(() => {
    const byDay = [...new Map(data).entries()].map(([time, value]) => ({ time: time as Time, value }));
    const c = createChart(box.current!, {
      autoSize: true, layout: { background: { color: C.bg }, textColor: C.ink2, fontFamily: `"Atkinson Hyperlegible Next Variable", system-ui, sans-serif` },
      grid: { vertLines: { visible: false }, horzLines: { color: C.grid } }, rightPriceScale: { borderVisible: false }, timeScale: { borderColor: C.grid },
      handleScroll: false, handleScale: false, localization: { priceFormatter: (x: number) => usd(x) },
    });
    const s = c.addSeries(AreaSeries, { lineColor: C.entry, lineWidth: 2, topColor: "rgba(114,169,236,.18)", bottomColor: "rgba(114,169,236,0)", lastValueVisible: false, priceLineVisible: false });
    s.setData(byDay);
    c.timeScale().fitContent();
    c.subscribeCrosshairMove((p) => {
      const d = p.seriesData.get(s) as { time: string; value: number } | undefined;
      setAt(d ? `${isoDay(d.time)}: ${usd(d.value)}` : "");
    });
    return () => c.remove();
  }, [data]);
  return <figure><figcaption>Running result for one contract, after costs <span>{at}</span></figcaption><div className="equity" ref={box} role="img" aria-label="Running result per session" /></figure>;
}

export function Results() {
  const { data, error } = useLoad<Report[]>("backtests");
  const [i, setI] = useState(0);
  if (error) return <p className="empty">{error}</p>;
  if (!data) return <p className="empty">Loading.</p>;
  if (!data.length) return (
    <div className="empty">
      <h1>No backtests yet</h1>
      <p>A backtest needs past NQ or MNQ prices. The setup guide explains how to download a year of trades from Databento or import a 1-minute chart export, and then how to run it.</p>
      <p>Trade-by-trade data is needed to test Model C and to know whether the stop or the target came first. With 1-minute candles alone, trades that depend on it are marked ambiguous.</p>
    </div>);
  const r = data[i], o = r.overall, w = r.walk_forward;
  const groups = [...new Set(r.variants.map((x) => x.group!))];
  return (
    <>
      <div className="toolbar"><label>Backtest <select value={i} onChange={(e) => setI(+e.target.value)}>{data.map((x, n) => <option key={x.name} value={n}>{x.synthetic ? "Synthetic, " : ""}{x.instrument} {x.from} to {x.to}, run {x.created.replace("T", " ")}</option>)}</select></label></div>
      {r.synthetic && <p className="banner watch">These prices were invented to test the software. The results say nothing about whether the strategy makes money.</p>}
      <p className="lead">{r.sessions} sessions, {r.tick_sessions} with trade-by-trade prices and {r.bar_sessions} with 1-minute candles only. One contract, after ${r.costs.commission_per_side.toFixed(2)} commission per side, {r.costs.slip_points} points of slippage on market fills and {r.costs.delay_s} seconds for you to react.</p>
      <h2>Your settings</h2>
      <Table first="Period" rows={[["All sessions", o], ["First 70%", r.in_sample], [`Last 30%, from ${r.out_of_sample.from}`, r.out_of_sample]]} />
      <p>{o.setups} setups led to {o.armed} armed and {o.signals} entry signals. {o.missed} ran away before a manual fill, {o.skipped} came during another trade or past the daily limit, {o.too_big} were over the risk limit.{o.ambiguous > 0 && ` ${o.ambiguous} trades are ambiguous and left out; at worst they change the result by ${signed(o.ambiguous_worst_net, usd)}.`}</p>
      {r.equity.length > 1 && <Equity data={r.equity} />}
      {Object.entries(r.breakdowns).map(([k, g]) => <details key={k}><summary>By {k === "Time of day (ET)" ? "time of day, Eastern" : k.toLowerCase()}</summary><Table first={k} rows={Object.entries(g).map(([n, s]) => [cap(n.replace(/^\d /, "")), s])} /></details>)}
      {groups.length > 0 && <><h2>One change at a time</h2><p>With this many comparisons some look good by luck. A better row here is a question to test on new data, not a reason to switch.</p>
        {groups.map((g) => <details key={g}><summary>{g}</summary><Table first={g} rows={[["Your settings", o], ...r.variants.filter((x) => x.group === g).map((x): [string, Stats] => [x.name!, x])]} /></details>)}</>}
      <h2>Walk-forward test</h2>
      {w.error ? <p>{w.error}.</p> : <>
        <p>Settings were chosen using only earlier sessions, then scored on the next unseen block.</p>
        <Table first="Settings" rows={[["Tuned on the past", w.tuned_out_of_sample!], ["Yours, same period", w.yours_same_period!]]} />
        <details><summary>Each block</summary><div className="scroll"><table className="list"><thead><tr><th>Tested</th><th>Chosen</th><th className="num">Trades</th><th className="num">Tuned</th><th className="num">Yours</th></tr></thead><tbody>{w.folds!.map((f) => <tr key={f.test_from}><td>{f.test_from} to {f.test_to}</td><td>{f.chosen}</td><td className="num">{f.test_trades}</td><td className="num">{r2(f.test_expectancy_r)}</td><td className="num">{r2(f.yours_expectancy_r)}</td></tr>)}</tbody></table></div></details></>}
    </>
  );
}
