import {
  CandlestickSeries, createChart, CrosshairMode, LineStyle, TickMarkType, type IChartApi,
  type ISeriesApi, type ISeriesPrimitive, type IPrimitivePaneRenderer, type IPrimitivePaneView,
  type SeriesAttachedParameter, type Time, type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef } from "react";
import { live } from "./api";
import { minute, px, time } from "./format";
import type { Bar, View } from "./types";

export const C = {
  bg: "#161C24", ink: "#E8ECF1", ink2: "#A3AFBD", ink3: "#7A8797", grid: "#202934",
  up: "#2AA396", down: "#E5604E", watch: "#E0AE4A", entry: "#72A9EC",
};
const FONT = `12px "Atkinson Hyperlegible Next Variable", system-ui, sans-serif`;

/** rank: 0 trade plan, 1 Fibonacci, 2 liquidity level. Lower ranks claim their place first. */
interface Tag { y: number; text: string; color: string; rank: 0 | 1 | 2 }

type Target = Parameters<IPrimitivePaneRenderer["draw"]>[0];

/** Liquidity levels, the Fibonacci leg, the entry zone and the trade plan. Lines go behind the
 *  candles; labels and the entry marker go in front of them and of the grid. */
class Overlay implements ISeriesPrimitive<Time> {
  view: View | null = null;
  private tags: Tag[] = [];
  private entry: { x: number; y: number; up: number } | null = null;
  private views: IPrimitivePaneView[] = [
    { zOrder: () => "bottom", renderer: () => ({ draw: (t) => this.lines(t) }) },
    { zOrder: () => "top", renderer: () => ({ draw: (t) => this.labels(t) }) },
  ];
  private p!: SeriesAttachedParameter<Time>;
  attached(p: SeriesAttachedParameter<Time>) { this.p = p; }
  update(v: View | null) { this.view = v; this.p?.requestUpdate(); }
  paneViews() { return this.views; }

  private lines(target: Target) {
    const v = this.view;
    this.tags = []; this.entry = null;
    if (!v) return;
    target.useMediaCoordinateSpace(({ context: g, mediaSize: { width: w, height: h } }) => {
      const s = this.p.series, ts = this.p.chart.timeScale();
      const y = (p: number) => s.priceToCoordinate(p) ?? -999;
      const x = (t: number) => ts.timeToCoordinate((Math.floor(t / 60) * 60) as UTCTimestamp) ?? 0;
      const tags = this.tags;
      const line = (p: number, from: number, color: string, dash: number[] = [], width = 1) => {
        const yy = y(p);
        if (yy < 0 || yy > h) return false;
        g.strokeStyle = color; g.lineWidth = width; g.setLineDash(dash);
        g.beginPath(); g.moveTo(Math.max(0, from), yy); g.lineTo(w, yy); g.stroke(); g.setLineDash([]);
        return true;
      };
      const st = v.setup, sig = st?.signal;
      const showSetup = st && (["fib", "armed", "signaled"].includes(st.state) ||
        v.now - (st.end_ts ?? 0) < 900);
      const taken = new Set<number>();
      if (st && showSetup) {
        const dead = ["invalidated", "expired"].includes(st.state);
        const from = Math.min(x(st.sweep_bar), x(st.disp_bar));
        const [a, b] = [y(st.zone[0]), y(st.zone[1])].sort((m, n) => m - n);
        g.globalAlpha = dead ? 0.35 : 1;
        g.fillStyle = "rgba(224,174,74,.17)";
        g.fillRect(from, a, w - from, b - a);
        g.strokeStyle = C.ink3; g.lineWidth = 1; g.setLineDash([3, 3]);   // the measured leg
        g.beginPath(); g.moveTo(x(st.sweep_bar), y(st.sweep_price)); g.lineTo(x(st.disp_bar), y(st.disp_price)); g.stroke();
        g.setLineDash([]);
        for (const [r, p] of st.fib) {
          const eq = p === st.equilibrium;
          if (line(p, from, eq ? C.watch : C.ink3, eq ? [] : [2, 4], eq ? 1.5 : 1)) {
            const label = r === 1 ? "1.0 sweep" : r === 0 ? "0.0 displacement" : eq ? `${r} equilibrium` : String(r);
            tags.push({ y: y(p), text: label, color: eq ? C.watch : C.ink2, rank: 1 });
          }
          taken.add(p);
        }
        g.globalAlpha = 1;
        const plan = sig?.plan ?? v.preview;
        if (plan && !dead) {
          const x0 = sig ? x(sig.ts) : w * 0.55, ghost = !sig;
          const mark = (p: number, text: string, color: string) => {
            if (line(p, x0, color, ghost ? [6, 5] : [], ghost ? 1 : 2)) tags.push({ y: y(p), text: `${text} ${px(p)}`, color, rank: 0 });
          };
          mark(plan.stop, "Stop", C.down);
          mark(plan.entry, sig ? "Entry" : "Entry from", C.entry);
          mark(plan.tp1, "TP1", C.up);
          if (plan.tp2 != null) mark(plan.tp2, "TP2", C.up);
        }
        if (sig) this.entry = { x: x(sig.ts), y: y(sig.price), up: st.direction === "long" ? 1 : -1 };
      }
      for (const l of v.levels) {
        if (taken.has(l.price)) continue;
        const forming = l.status === "forming";
        if (line(l.price, x(l.origin_ts), forming ? "#364251" : "#4A5868", forming ? [2, 3] : []))
          tags.push({ y: y(l.price), text: l.label, color: C.ink2, rank: 2 });
      }
    });
  }

  private labels(target: Target) {
    target.useMediaCoordinateSpace(({ context: g, mediaSize: { width: w } }) => {
      if (this.entry) {
        const { x, y, up } = this.entry;
        g.beginPath(); g.moveTo(x, y); g.lineTo(x - 7, y + 12 * up); g.lineTo(x + 7, y + 12 * up); g.closePath();
        g.strokeStyle = C.bg; g.lineWidth = 3; g.stroke();
        g.fillStyle = C.entry; g.fill();
      }
      g.font = FONT; g.textBaseline = "middle";
      // Labels sit at the right edge: prices and levels above their line, Fibonacci ratios below.
      // Plan labels move to stay readable; any other label that would overlap is dropped.
      g.textAlign = "right";
      const used: number[] = [];
      for (const t of this.tags.sort((m, n) => m.rank - n.rank)) {
        let yy = t.y + (t.rank === 1 ? 9 : -8);
        if (t.rank === 0) while (used.some((u) => Math.abs(u - yy) < 14)) yy -= 14;
        else if (used.some((u) => Math.abs(u - yy) < 14)) continue;
        used.push(yy);
        g.fillStyle = C.bg;
        const tw = g.measureText(t.text).width;
        g.fillRect(w - tw - 11, yy - 7, tw + 8, 14);
        g.fillStyle = t.color;
        g.fillText(t.text, w - 7, yy);
      }
    });
  }
  autoscaleInfo() {
    const v = this.view, st = v?.setup;
    const plan = st?.signal?.plan ?? v?.preview;
    if (!st || !plan || !["fib", "armed", "signaled"].includes(st.state)) return null;
    const ps = [plan.stop, plan.tp1, st.sweep_price, ...(plan.tp2 != null ? [plan.tp2] : [])];
    return { priceRange: { minValue: Math.min(...ps), maxValue: Math.max(...ps) } };
  }
}

const candle = (b: Bar) => ({ time: b[0] as UTCTimestamp, open: b[1], high: b[2], low: b[3], close: b[4] });

export function Chart() {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const chart: IChartApi = createChart(box.current!, {
      autoSize: true,
      layout: { background: { color: C.bg }, textColor: C.ink2, fontSize: 12, fontFamily: `"Atkinson Hyperlegible Next Variable", system-ui, sans-serif` },
      grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: C.grid },
      timeScale: {
        borderColor: C.grid, timeVisible: true, rightOffset: 14, barSpacing: 9, minBarSpacing: 1,
        tickMarkFormatter: (t: Time, k: TickMarkType) => k <= TickMarkType.DayOfMonth
          ? new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", month: "short", day: "numeric" }).format(Number(t) * 1000)
          : minute(Number(t)),
      },
      localization: { timeFormatter: (t: Time) => `${time(Number(t))} ET`, priceFormatter: px },
    });
    const series: ISeriesApi<"Candlestick"> = chart.addSeries(CandlestickSeries, {
      // Rising candles are hollow, so direction does not rest on colour alone.
      upColor: C.bg, borderUpColor: C.up, wickUpColor: C.up,
      downColor: C.down, borderDownColor: C.down, wickDownColor: C.down,
      priceLineStyle: LineStyle.Dotted, priceLineColor: C.ink3,
      priceFormat: { type: "price", precision: 2, minMove: 0.25 },
    });
    const overlay = new Overlay();
    series.attachPrimitive(overlay);
    let shown: Bar[] | null = null, epoch = -1, last = 0;       // last = newest candle drawn
    const all = () => { series.setData(live.bars.map(candle)); last = live.bars.at(-1)?.[0] ?? 0; };
    const draw = () => {
      const v = live.view;
      if (!v) return;
      if (live.bars !== shown) {
        const news = live.bars.filter((b) => b[0] > (shown?.at(-1)?.[0] ?? 0));
        if (epoch !== v.epoch || news.some((b) => b[0] < last)) all();
        else for (const b of news) { series.update(candle(b)); last = b[0]; }
        if (epoch !== v.epoch && live.bars.length)
          chart.timeScale().setVisibleLogicalRange({ from: live.bars.length - 70, to: live.bars.length + 14 });
        if (live.bars.length) epoch = v.epoch;
        shown = live.bars;
      }
      if (v.bar && v.bar[0] >= last) { series.update(candle(v.bar)); last = v.bar[0]; }
      overlay.update(v);
    };
    draw();
    const off = live.subscribe(draw);
    return () => { off(); chart.remove(); };
  }, []);
  return <div className="chart" ref={box} role="img" aria-label="One-minute candles with liquidity levels, the Fibonacci zone and the trade plan" />;
}
