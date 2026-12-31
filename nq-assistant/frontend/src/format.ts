const zone = "America/New_York";
const T = new Intl.DateTimeFormat("en-US", { timeZone: zone, hour: "numeric", minute: "2-digit", second: "2-digit" });
const M = new Intl.DateTimeFormat("en-US", { timeZone: zone, hour: "numeric", minute: "2-digit" });
const D = new Intl.DateTimeFormat("en-US", { timeZone: zone, weekday: "short", month: "short", day: "numeric" });

export const time = (ts: number) => T.format(ts * 1000);
export const minute = (ts: number) => M.format(ts * 1000);
export const day = (ts: number) => D.format(ts * 1000);
export const isoDay = (d: string) => day(Date.parse(`${d}T12:00:00-05:00`) / 1000);
export const px = (x: number | null | undefined) =>
  x == null ? "" : x.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const pts = (x: number) => x.toLocaleString("en-US", { maximumFractionDigits: 2 });
export const usd = (x: number, digits = 0) =>
  x.toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: digits, maximumFractionDigits: digits });
export const signed = (x: number, f: (n: number) => string = pts) => (x > 0 ? "+" : x < 0 ? "−" : "") + f(Math.abs(x));
export const rr = (x: number | null) => (x == null ? "" : `1:${x.toFixed(2)}`);
export const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
export function span(s: number) {
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  if (h >= 48) return `${Math.round(h / 24)} days`;
  return h ? `${h} h ${m} min` : m >= 5 ? `${m} min` : `${m}:${String(s % 60).padStart(2, "0")}`;
}
