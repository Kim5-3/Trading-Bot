# H1 six-vote strategy: BUY trades vs SELL trades – 11 Dec 2026 (run locally)

**Why:** the 19-year daily test (`2026-12-11-classic-strategies.md`) found that long trades worked on gold and short trades lost.
This test checks whether the same holds for the bot's own H1 signals.

**Method:** the same as `research compare`.
- H1, 24 Jan 2020 – 4 Dec 2026.
- Split by time:
  - train: to 27 Mar 2024
  - validation: to 12 Aug 2025
  - final test: to 5 Dec 2026
- Fills on M5 candles 5 minutes after the signal candle closes; spread and slippage costs included.
- BUY and SELL positions are simulated independently, so the BUY rows are exactly a BUY-only version.
- All 17 variants were run.

## Default rules (score ≥ 5, 1:2, HTF filter)

| Period | BUY | SELL |
|---|---|---|
| Train | +0.12R (105 trades, 42% win) | −0.11R (84, 33%) |
| Validation | +0.33R (56, 52%) | −0.03R (14, 36%) |
| Final test | +0.06R (38, 37%) | **+0.24R (39, 41%)** |
| All | **+0.17R** (199), range −0.01..+0.35 | 0.00R (137) |

- BUY was positive in all three periods; SELL was negative in two.
- In the most recent period, SELL did better than BUY in most variants. Gold was choppier in this period.

## Best combination: BUY only + "no chasing" (entry within 1.5 ATR of EMA20)

| Period | BUY | SELL |
|---|---|---|
| Train | **+0.43R** (47 trades, 53% win) | −0.19R (53) |
| Validation | **+0.56R** (28, 61%) | −0.42R (5) |
| Final test | **+0.26R** (17, 41%) | −0.55R (17) |
| All | **+0.44R, 53% win, range +0.16..+0.72, p = 0.001** (92 trades) | −0.28R, range −0.55..−0.01 |

## Caveats

- This combination was picked **after** looking at 17 variants × 2 directions (34 results), so selection bias applies.
- With a strict multiple-testing correction, p = 0.001 × 34 ≈ 0.03, which is still under 0.05.
- The final test has only 17 BUY trades.
- 2020–2026 was a strong gold bull market (about 1550 → 3700). Buy-side results may weaken if gold turns down for a long time.
- It gives about 92 trades in 6.9 years, roughly **1 signal a month**: fewer than now.

## Verdict

BUY-only with the no-chasing filter is the strongest result the research has found so far.
It was positive in train, validation and the final test, and the SELL side of the same rules lost.
It is a **candidate, not proven**. It needs live forward testing before real money.
