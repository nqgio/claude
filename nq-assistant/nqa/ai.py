"""Optional second opinion from Claude. It runs beside the detection engine, never in front of it:
alerts are already sent by the time this answers, and it cannot create, change or block one."""
from __future__ import annotations

import json
import logging
from datetime import date

from . import secrets
from .config import AiCfg
from .timeutil import fmt_et

log = logging.getLogger("nqa.ai")
# Dollars per million tokens (input, output), first-party API prices as of 2026-12.
PRICES = {"claude-opus-5-6": (4.0, 20.0), "claude-sonnet-5-6": (2.0, 10.0),
          "claude-haiku-5-5": (0.10, 0.50)}
ASPECTS = ("liquidity_sweep", "directional_bias", "displacement", "rejection", "nearby_liquidity",
           "choppiness", "strategy_consistency")
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["summary", "aspects", "reasons_to_avoid", "opinion"],
    "properties": {
        "summary": {"type": "string"},
        "aspects": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "rating", "why"],
            "properties": {"name": {"type": "string", "enum": list(ASPECTS)},
                           "rating": {"type": "string", "enum": ["strong", "mixed", "weak"]},
                           "why": {"type": "string"}}}},
        "reasons_to_avoid": {"type": "array", "items": {"type": "string"}},
        "opinion": {"type": "string", "enum": ["favourable", "neutral", "unfavourable"]},
    },
}
SYSTEM = """You review one trade setup on 1-minute Nasdaq-100 futures for a discretionary trader who \
places every order by hand. A rule engine has already checked the mechanical conditions; its \
measurements are in the data and are facts, so do not re-derive them. Your part is judgement about \
context the rules cannot see.

The trader's model: directional bias, liquidity sweep, displacement, Fibonacci 0.5-0.705 retracement, \
equilibrium rejection, retest, entry, opposing liquidity. They deliberately do not use lower \
timeframes, volume or money profiles, volume imbalances, RSI, MACD, moving averages, or mandatory \
fair value gaps, so do not bring those up.

Rate each of the seven aspects once and explain it in one or two plain sentences that cite prices or \
times from the data. For choppiness, "strong" means clean and "weak" means choppy. List concrete \
reasons to avoid the setup, or none. Never state a win probability, confidence percentage or \
expected return: no statistics support one. If the data is too thin to judge something, say so."""


def cost(model: str, inp: int, out: int) -> float | None:
    p = PRICES.get(model)
    return None if p is None else (inp * p[0] + out * p[1]) / 1e6


def build_input(setup: dict, bars: list, levels: list[dict], bias: dict) -> str:
    keep = ("direction", "sweep_level", "all_levels", "sweep_price", "disp_price", "displacement",
            "fib", "zone", "rejection", "bias")
    return json.dumps({
        "setup": {k: setup[k] for k in keep},
        "bias_components": bias,
        "untouched_levels": [{k: l[k] for k in ("label", "side", "price")} for l in levels
                             if l["status"] == "active"],
        "bars_et_o_h_l_c": [[fmt_et(b[0], False), *b[1:5]] for b in bars[-75:]],
    }, separators=(",", ":"))


class Analyst:
    def __init__(self, cfg: AiCfg) -> None:
        self.cfg, self.day, self.calls, self.spent = cfg, None, 0, 0.0

    async def analyse(self, content: str, client=None) -> dict:
        """Returns the opinion, or {"error": ...}. Never raises."""
        import anthropic
        today = date.today()
        if self.day != today:
            self.day, self.calls = today, 0
        if self.calls >= self.cfg.max_calls_per_day:
            return {"error": f"Daily limit of {self.cfg.max_calls_per_day} AI reviews reached"}
        key = secrets.get("anthropic_api_key")
        if not key and client is None:
            return {"error": "No Anthropic API key saved"}
        self.calls += 1
        try:
            async with (client or anthropic.AsyncAnthropic(api_key=key, timeout=self.cfg.timeout_s,
                                                           max_retries=1)) as c:
                r = await c.beta.messages.create(
                    model=self.cfg.model, max_tokens=8000, system=SYSTEM,
                    messages=[{"role": "user", "content": content}],
                    output_config={"effort": "medium",
                                   "format": {"type": "json_schema", "schema": SCHEMA}},
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        except anthropic.AuthenticationError:
            return {"error": "Anthropic rejected the API key"}
        except anthropic.RateLimitError:
            return {"error": "Anthropic rate limit reached"}
        except anthropic.APITimeoutError:
            return {"error": "The AI review timed out"}
        except anthropic.APIStatusError as e:
            log.warning("AI review failed: HTTP %s", e.status_code)
            return {"error": f"Anthropic returned HTTP {e.status_code}"}
        except anthropic.APIConnectionError:
            return {"error": "Could not reach Anthropic"}
        usd = cost(r.model, r.usage.input_tokens, r.usage.output_tokens)
        self.spent += usd or 0
        if r.stop_reason != "end_turn":
            return {"error": f"The AI review stopped early ({r.stop_reason})"}
        try:
            d = json.loads("".join(b.text for b in r.content if b.type == "text"))
            assert set(SCHEMA["required"]) <= d.keys()
        except (ValueError, AssertionError):
            return {"error": "The AI review came back malformed"}
        return d | {"model": r.model, "cost_usd": usd}
