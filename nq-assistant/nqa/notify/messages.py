"""Notification wording. Plain functions of a setup snapshot, so they are easy to test."""
from __future__ import annotations

from ..timeutil import fmt_et


def n(x: float) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".") if x % 1 == 0 else f"{x:,.2f}"


def _zone(d: dict) -> str:
    lo, hi = sorted(d["zone"])
    return f"{n(lo)}–{n(hi)}"


def developing(root: str, d: dict) -> tuple[str, str]:
    short = d["direction"] == "short"
    return (f"{root} | {'BEARISH' if short else 'BULLISH'} SETUP DEVELOPING",
            f"{'Buy' if short else 'Sell'}-side liquidity swept: {d['sweep_level']['label']} "
            f"{n(d['sweep_level']['price'])}.\n"
            f"{'Bearish' if short else 'Bullish'} displacement detected.\n"
            f"Equilibrium: {n(d['equilibrium'])}\nEntry zone: {_zone(d)}\n"
            f"Waiting for rejection. Levels move if a new {'low' if short else 'high'} forms.")


def armed(root: str, d: dict) -> tuple[str, str]:
    return (f"{root} | {d['direction'].upper()} SETUP ARMED",
            f"Equilibrium rejection confirmed.\nWatch for a retest.\n"
            f"Equilibrium: {n(d['equilibrium'])}\nEntry zone: {_zone(d)}\n"
            f"Invalidation: {n(d['sweep_price'])}")


def rr_wait(root: str, d: dict) -> tuple[str, str]:
    p = d["plan"]
    return (f"{root} | RETEST, REWARD-TO-RISK TOO LOW",
            f"{d['direction'].capitalize()} retest at {n(d['price'])} offers only 1:{p['rr']:.2f}.\n"
            f"No entry alert unless price goes deeper into {_zone(d)}.")


def entry(root: str, d: dict) -> tuple[str, str]:
    t = d["signal"]
    p = t["plan"]
    head = f"{root} | POTENTIAL {d['direction'].upper()} ENTRY"
    lines = [f"Entry model: {t['model']} - {t['model_name']}", f"Current price: {n(d['price'])}",
             f"Entry zone: {_zone(d)}", f"Stop loss: {n(p['stop'])}  ({n(p['risk_pts'])} pts)",
             f"TP1: {n(p['tp1'])}  (1:{p['rr1']:.2f})"]
    lines.append(f"TP2: {n(p['tp2'])}  (1:{p['rr2']:.2f}, {p['tp2_label']})" if p["tp2"] is not None
                 else "TP2: no further liquidity nearby")
    if not p["rr_ok"]:
        lines.append("Reward-to-risk is BELOW your minimum.")
    if p["no_trade"]:
        head = f"{root} | NO TRADE ({d['direction']} entry)"
        lines.append(f"NO TRADE: {p['no_trade']}")
    else:
        each = " per account" if p["accounts"] > 1 else ""
        lines.append(f"Size: {p['contracts']} {root}{each}, risk ${p['risk_usd']:,.0f}{each}")
    lines += [f"Time: {fmt_et(t['ts'])}", "Review chart before executing."]
    return head, "\n".join(lines)


def invalidated(root: str, d: dict) -> tuple[str, str]:
    return f"{root} | SETUP CANCELLED", f"{d['direction'].capitalize()} setup. Reason: {d['reason']}."


BUILD = {"developing": developing, "armed": armed, "rr_wait": rr_wait, "entry": entry,
         "invalidated": invalidated}
