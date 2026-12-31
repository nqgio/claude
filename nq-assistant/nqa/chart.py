"""Static SVG of a setup for the journal, readable long after the session."""
from __future__ import annotations

from .timeutil import fmt_et

W, H, L, R, TOP, BOT = 1000, 560, 12, 138, 38, 30
UP, DOWN, INK, MUTED, BG = "#2aa396", "#e5604e", "#e8ecf1", "#a9b5c2", "#161c24"


def svg(symbol: str, d: dict, bars: list[list]) -> str:
    if not bars:
        return ""
    sig = d.get("signal")
    lines = [(f"{r:g}", p, MUTED) for r, p in d["fib"]]
    if sig:
        p = sig["plan"]
        lines += [("Stop", p["stop"], DOWN), ("TP1", p["tp1"], UP), ("Entry", sig["price"], "#72a9ec")]
        if p["tp2"] is not None:
            lines.append(("TP2", p["tp2"], UP))
    ys = [b[2] for b in bars] + [b[3] for b in bars] + [x[1] for x in lines]
    lo, hi = min(ys), max(ys)
    pad = (hi - lo) * .04 or 1
    lo, hi = lo - pad, hi + pad
    step = (W - L - R) / len(bars)
    x = lambda i: L + step * (i + .5)                                # noqa: E731
    y = lambda p: TOP + (hi - p) / (hi - lo) * (H - TOP - BOT)       # noqa: E731
    z = sorted(y(p) for p in d["zone"])
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
         f'font-family="Segoe UI,system-ui,sans-serif" font-size="14">',
         f'<rect width="{W}" height="{H}" fill="{BG}"/>',
         f'<text x="{L}" y="25" fill="{INK}" font-size="17">{symbol}  {d["direction"].upper()}  '
         f'{d["date"]}  1m</text>',
         f'<rect x="{L}" y="{z[0]:.1f}" width="{W - L - R}" height="{z[1] - z[0]:.1f}" '
         f'fill="#e0b341" opacity=".13"/>']
    for i, b in enumerate(bars):
        c = UP if b[4] >= b[1] else DOWN
        a, e = sorted((y(b[1]), y(b[4])))
        o.append(f'<path d="M{x(i):.1f} {y(b[2]):.1f}V{y(b[3]):.1f}" stroke="{c}"/>'
                 f'<rect x="{x(i) - step * .32:.1f}" y="{a:.1f}" width="{step * .64:.1f}" '
                 f'height="{max(1, e - a):.1f}" fill="{BG if c == UP else c}" stroke="{c}"/>')
        if i % 10 == 0:
            o.append(f'<text x="{x(i):.1f}" y="{H - 8}" fill="{MUTED}" text-anchor="middle">'
                     f'{fmt_et(b[0], False)[:-6]}</text>')
    last = None
    for name, p, c in sorted(lines, key=lambda t: -t[1]):
        yy = y(p)
        o.append(f'<path d="M{L} {yy:.1f}H{W - R}" stroke="{c}" stroke-dasharray="4 4" opacity=".7"/>')
        ty = yy + 4 if last is None or yy + 4 - last >= 15 else last + 15
        o.append(f'<text x="{W - R + 6}" y="{ty:.1f}" fill="{c}">{name} {p:,.2f}</text>')
        last = ty
    o.append("</svg>")
    return "".join(o)
