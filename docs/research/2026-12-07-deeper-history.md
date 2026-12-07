# Research results – 7 Dec 2026 (deeper history, GitHub Research run #1)

**Data:** Twelve Data XAU/USD.
- M15: 87,660 candles, 13 Apr 2023 – 6 Dec 2026 (3.6 years).
- H1: 40,812 candles, 24 Jan 2020 – 4 Dec 2026.

**Method:** same as the 5 Dec round.
- Split by time: 60% train, 20% validation, 20% untouched final test.
- Fills 5 minutes after the signal candle closes, on M5 candles where available.
- Costs: spread 0.25 and slippage 0.10.
- A candle that touches both stop loss and take profit counts as a loss.
- New: no trades in the 2 h before the weekend close or within 30 min of the daily rollover.

## Six-vote strategy

| | M15 | H1 |
|---|---|---|
| Default rules, train | −0.07R (495 trades) | +0.03R (189) |
| Default rules, validation | −0.09R (183) | +0.32R (71) |
| Chosen variant | none qualified | no chasing (≤ 1.5 ATR from EMA20) |
| Final test (unseen) | — | −0.14R, 95% range −0.58..+0.29 (34 trades) |
| Walk-forward out-of-sample | **−0.44R, 95% range −0.79..−0.09 (43 trades, p = 0.99)** | +0.09R, range −0.19..+0.38 (87 trades) |

**Verdicts:**
- **M15 loses after costs.** It is negative in train and validation, and its walk-forward range is entirely below zero.
- H1 is not proven; it sits around break-even.

## Independent setups

- **M15:**
  - Candidates were the squeeze breakout and the previous-day high/low sweep, both with the HTF filter.
  - Both failed the final test: −0.02R (209 trades) and −0.09R (126 trades).
  - Walk-forward: +0.08R, range −0.10..+0.27.
- **H1:**
  - Candidates were the volatility squeeze breakout with the HTF filter (final test +0.19R, range −0.09..+0.48, 91 trades)
    and without it (+0.10R, range −0.14..+0.35, 114 trades).
  - Walk-forward: +0.03R, range −0.14..+0.19.

## Decision (user approved, 7 Dec 2026)

- **Live signals: H1 only** (`timeframes: [H1]`). M15 live signals stopped.
- The monthly Research run still tests M15, so a change in behaviour would show up.
- The H1 squeeze breakout stays in the forward test, without alerts. Nothing is proven to have an edge.
