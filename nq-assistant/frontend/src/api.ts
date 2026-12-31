import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { Bar, Message, Note, View } from "./types";

export async function api<T = any>(path: string, method = "GET", body?: unknown): Promise<T> {
  const r = await fetch(`/api/${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    const d = await r.json().catch(() => null);
    const m = d?.detail;
    throw new Error(Array.isArray(m)
      ? m.map((x) => `${x.field ?? x.loc?.at(-1) ?? ""}: ${x.msg}`).join("\n")
      : m ?? `The app answered with an error (${r.status})`);
  }
  return r.json();
}

/** Live state. Kept outside React so five updates a second only redraw what uses them. */
class Live {
  view: View | null = null;
  bars: Bar[] = [];
  notes: Note[] = [];
  online = false;
  private subs = new Set<() => void>();
  private last = 0;

  constructor() {
    this.open();
    setInterval(() => {           // the server sends five times a second, so silence is a failure
      if (this.online && Date.now() - this.last > 3000) this.sock?.close();
    }, 1000);
  }
  private sock: WebSocket | null = null;

  private open() {
    const s = (this.sock = new WebSocket(`ws://${location.host}/ws`));
    s.onmessage = (e) => {
      const m: Message = JSON.parse(e.data);
      this.last = Date.now();
      if (m.bars) this.bars = m.bars;
      else if (m.new_bars) {
        const from = m.new_bars[0]?.[0] ?? 0;
        this.bars = [...this.bars.filter((b) => b[0] < from), ...m.new_bars];
      }
      if (m.notifications) this.notes = m.notifications;
      this.view = m;
      this.online = true;
      this.emit();
    };
    s.onclose = () => {
      this.online = false;
      this.emit();
      setTimeout(() => this.open(), 1000);
    };
  }
  private emit() { this.subs.forEach((f) => f()); }
  subscribe = (f: () => void) => { this.subs.add(f); return () => { this.subs.delete(f); }; };
}
export const live = new Live();

export const useView = () => useSyncExternalStore(live.subscribe, () => live.view);
export const useNotes = () => useSyncExternalStore(live.subscribe, () => live.notes);
export const useOnline = () => useSyncExternalStore(live.subscribe, () => live.online);

/** Load once and whenever `path` changes. `reload` fetches again without blanking the page. */
export function useLoad<T>(path: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [n, setN] = useState(0);
  const current = useRef(path);
  current.current = path;
  useEffect(() => {
    api<T>(path).then((d) => {
      if (current.current === path) { setData(d); setError(""); }
    }, (e) => setError(e.message));
  }, [path, n]);
  return { data, error, reload: () => setN((x) => x + 1) };
}
