# Research results – 5 Dec 2026 (rounds 1 and 2)

Data: Twelve Data XAU/USD. M15 and M5 from 22 May 2025, H1 and H4 from 24 Jan 2020, to 4 Dec 2026.
Weekend-close candles removed. Split by time: 60% train, 20% validation, 20% final test.
Fills 5 minutes after the signal candle closes, on M5 candles where available. Spread 0.25, slippage 0.10
per fill. If the stop and target are hit in the same candle, the trade counts as a loss.
Results are in R (multiples of the planned loss).

## Current six-vote strategy (17 variants)

| | M15 | H1 |
|---|---|---|
| Default rules, train | −0.10R (230 trades) | +0.02R (191) |
| Default rules, validation | +0.18R (80) | +0.26R (70) |
| Chosen on validation | ATR trailing stop | no chasing (≤ 1.5 ATR from EMA20) |
| Final test (unseen) | −0.16R, 95% range −0.41..+0.09, 82 trades | −0.09R, 95% range −0.52..+0.35, 35 trades |
| Walk-forward out-of-sample | +0.03R, range −0.20..+0.27, 152 trades, p = 0.39 | +0.10R, range −0.18..+0.37, 86 trades, p = 0.24 |

Verdict: **no statistically supported edge.** A closer target (1:1) raises the win rate to about 58%
but does not raise expectancy.

## Independent setups (14 setups × with/without HTF filter = 28 per timeframe)

Most setups are slightly negative after costs on both timeframes.

- **Clearly negative on both timeframes:** S/R bounce, momentum continuation, liquidity sweep reversal and
  candle pattern at level (train).
- **Candidates** (positive on both train and validation, ≥ 30 trades each):
  - M15: volatility squeeze breakout with HTF filter. Final test −0.09R (80 trades).
  - M15: previous-day high/low sweep with HTF filter. Final test −0.06R (59 trades).
  - H1: volatility squeeze breakout with HTF filter. Final test **+0.19R**, range −0.09..+0.48, 91 trades.
  - H1: volatility squeeze breakout without HTF filter. Final test +0.10R, range −0.14..+0.35, 114 trades.
- **Walk-forward** (pick the best setup on earlier data, then test on the next block):
  - M15: +0.03R, range −0.21..+0.27, 114 trades.
  - H1: +0.02R, range −0.14..+0.18, 234 trades.

Verdict: **no setup is statistically proven.** The H1 volatility squeeze breakout with the HTF filter is the
only one positive in all three periods. It is worth forward-testing; it is not ready to trade.

## Not changed in config.yaml

No filter or setup was switched on, because none passed the unseen final test with a 95% range above zero.
