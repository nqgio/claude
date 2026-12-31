export type Bar = [ts: number, o: number, h: number, l: number, c: number, v: number];
export type Direction = "short" | "long";
export type Kind = "LIVE" | "SIM" | "REPLAY";

export interface Level {
  id: string; kind: string; side: "high" | "low"; price: number; label: string;
  status: string; origin_ts: number;
}
export interface Plan {
  direction: Direction; entry: number; stop: number; tp1: number; tp1_label: string;
  tp2: number | null; tp2_label: string | null; risk_pts: number; reward1_pts: number;
  reward2_pts: number | null; rr1: number; rr2: number | null; rr: number; target: number;
  contracts: number; risk_usd: number; reward1_usd: number; reward2_usd: number | null;
  one_lot_risk_usd: number; accounts: number; total_risk_usd: number; rr_ok: boolean;
  no_trade: string | null;
}
export interface Trigger {
  model: string; model_name: string; ts: number; price: number; enabled: boolean;
  notified: boolean; plan: Plan;
  sim: { outcome: string; points: number | null; mfe: number | null; mae: number | null };
}
export interface Step { label: string; state: "done" | "developing" | "failed" | "pending" }
export interface Setup {
  id: string; date: string; direction: Direction; state: string; sweep_level: Level;
  all_levels: string[]; sweep_price: number; sweep_ts: number; sweep_bar: number;
  disp_price: number; disp_bar: number; disp_ts: number;
  displacement: { score: number; size: number; atr: number;
    criteria: { name: string; ok: boolean; value: string }[] } | null;
  fib: [number, number][]; equilibrium: number; zone: [number, number];
  touched_ts: number | null; in_zone: boolean; armed_ts: number | null; bias: string;
  rejection: Bar | null; signal: Trigger | null; triggers: Record<string, Trigger>;
  reason: string | null; end_ts: number | null; checklist: Step[];
}
export interface Note {
  n: number; run: string; setup_id: string; stage: string; ts: number; title: string; body: string;
  status: string; channels: Record<string, string>; latency_ms: number | null;
}
export interface Ai {
  pending?: boolean; error?: string; summary?: string; opinion?: string;
  aspects?: { name: string; rating: string; why: string }[]; reasons_to_avoid?: string[];
  model?: string; cost_usd?: number | null;
}
export interface Track {
  id: string; direction: Direction; state: string; sweep: number; armed: number | null;
  entry: number | null; end: number | null;
}
export interface View {
  epoch: number; version: string; now: number; wall: number; mode: string; run: string;
  simulated: boolean; symbol: string; instrument: string; spec: { point_value: number; tick: number };
  price: number | null;
  feed: { state: string; detail: string; latency_ms: number | null; last_trade_age: number | null;
    ticks: number; late: number; incidents: number; clock_warning: boolean };
  phase: { name: string; ends: number; why: string | null };
  window: [number | null, number | null];
  bias: { value: string; manual: string | null; parts: { name: string; value: number; text: string }[] };
  levels: Level[]; setup: Setup | null; others: Setup[]; preview: (Plan & { price: number }) | null;
  track: Track[]; min_rr: number; ai: Ai | null; checklist: Step[]; atr: number; bar: Bar | null;
  bars_total: number;
  day: { trades: number; realized: number; max_trades: number; max_loss: number };
  news: { status: string; error?: string; fetched?: number;
    events: { ts: number; title: string; impact: string; currency: string; forecast: string;
      previous: string }[] };
  channels: Record<string, string>; summary: Summary | null;
}
export interface Message extends View { bars?: Bar[]; new_bars?: Bar[]; notifications?: Note[] }
export interface Summary {
  setups: number; armed: number; entries: number; sim_outcomes: Record<string, number>;
  sim_points: number; cancelled: Record<string, number>; trades: number; pnl: number;
  suppressed: number; data_incidents: number; data_bad_seconds: number;
  median_latency_ms: number | null; trades_received: number; final?: boolean;
}
export interface JournalRow {
  run: string; id: string; date: string; instrument: string; symbol: string; direction: Direction;
  state: string; model: string | null; data: Setup; ai: Ai | null; has_chart: boolean;
}
export interface TradeRow {
  n: number; run: string; setup_id: string | null; date: string; instrument: string;
  direction: Direction; contracts: number; accounts: number; entry_ts: number; entry: number;
  stop: number | null; target: number | null; exit_ts: number | null; exit: number | null;
  commission: number; notes: string; points: number | null; pnl_per_account: number | null;
  pnl_total: number | null;
}
