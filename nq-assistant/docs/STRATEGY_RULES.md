# How the strategy was turned into rules

This is your own model, inspired by Aval Trades' concepts. It is not presented as their official
strategy. Everything below can be changed on the Settings page. Shorts are described; longs are the
exact mirror and run through the same code.

## The part to decide first: reward-to-risk

With the stop at the sweep (1.0) and the target at the displacement extreme (0.0), an entry at
equilibrium (0.5) risks 0.5 of the leg plus the stop buffer to make 0.5. **That is always slightly
worse than 1:1, so it can never meet a 1:1.5 minimum.** Reaching 1:1.5 to that target needs an entry
at 0.60 or deeper.

What the app does by default:

- TP1 is the displacement extreme. TP2 is the next opposing liquidity beyond it, if there is some
  within one more leg length. The minimum is measured to TP2 when it exists, otherwise to TP1.
- If a retest does not offer the minimum, you get one "reward-to-risk too low" notice, and the entry
  alert waits until price goes deep enough into the zone or the setup ends.

To hear about every retest at 0.5 whatever the ratio, set *If reward-to-risk is too low* to *Alert
with a warning*, or lower the minimum.

## Step by step

1. **Bias.** Bullish, Bearish or Neutral from 1-minute structure, or your manual choice. By default
   it only blocks setups against it and is judged when the rejection confirms. A displacement leg
   sets the bias until a candle closes back beyond its 0.705.
2. **Liquidity sweep.** Price trades at least one tick beyond a level (previous day, Asia, London,
   premarket, swing or equal highs) and a candle closes back inside within 3 candles. A level that
   has been traded through is used up. Detection starts at 9:30.
3. **Displacement.** Within 15 candles of the sweep extreme, the move must be at least 2 times the
   average candle range and meet 4 of 5 criteria: that size, one large solid candle body, directness,
   consecutive candles in the same direction, and a break of nearby structure.
4. **Fibonacci.** 1.0 is the sweep wick, 0.0 the displacement wick. The 0.0 end follows new extremes
   until the rejection confirms, then both ends are frozen. If it moves, the zone has to be touched
   again.
5. **Rejection.** Price touches 0.5 or deeper, and a candle closes back beyond 0.5. That can be the
   same candle (a wick) or a later one (a close inside, then a close out). Candle colour is ignored.
6. **Entry**, from live trades while the candle is still forming:
   - **A**: the very next candle comes back to 0.5.
   - **B**: a later candle does, within 5 candles of the rejection.
   - **C**: price goes into the zone and trades back out through 0.5. This is read from the order of
     real trades and is never guessed from a finished candle.

   One setup gives at most one entry alert, naming the model that fired first. The others are still
   recorded for statistics.

## When a setup is cancelled

Price breaks the sweep extreme; a candle closes beyond 0.705; the retest does not come in 5 candles;
the target is reached first; no rejection comes within 60 candles; the bias is against it when
the rejection confirms; prices go missing; or 11:00 arrives. A setup is never announced again after that.

## Choices you did not specify

| Setting | Default |
|---|---|
| Stop buffer beyond the sweep | 2 points |
| Asia / London / premarket (Eastern) | 8 PM–12 AM / 2–5 AM / 4–9:30 AM |
| Previous day | full Globex day, 6 PM–5 PM |
| Swing highs and lows | 5 candles each side for liquidity, 3 for structure |
| Equal highs and lows | within 3 points |
| Hypothetical trades still open | closed at noon |
| Limits | $200 risk, $400 daily loss, 3 trades, 5 contracts, each per account |

## Known behaviour to watch

- **Small swings in a quiet range can qualify.** Displacement is measured against recent volatility,
  so when candles are small a leg of about 25 points can pass. In invented choppy sessions 17 of 24
  produced an entry. No rule was added for this. *Smallest displacement* on the Settings page filters
  them if you want it; it is off.
- **With a neutral bias both sides can be live.** The pullback of a short setup can itself form a
  long one.

## The worked example

`tests/test_example.py` replays your example: leg 27,720 to 27,628, equilibrium 27,674, 0.705 at
27,692.86. Candle 1 (open 27,660, wick 27,685, close 27,670) confirms the rejection and gives no
entry. Candle 2 opens at 27,670, and the trade at 27,674 fires Model A at once, before the candle
closes. If candle 2 falls away instead, A cannot fire, B keeps waiting and C needs a move back into
the zone and out. The dated examples you gave are not used anywhere in the code or its settings.
