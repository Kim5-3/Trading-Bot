# Classic, well-documented strategies on gold – 11 Dec 2026 (run locally)

**Question:** do the strategies with the strongest public evidence (trend following / momentum, time-of-day effects) work on XAU/USD after costs?

**Data:** Twelve Data XAU/USD daily candles, 23 Oct 2007 – 10 Dec 2026 (4,983 days, 19 years), and H1 candles 2020–2026.
Gold rose from 760 to 3698 (×4.9) over the daily period, with a 45% fall in 2011–2015.

**Method:**
- Decisions use the previous close only; fills at the next day's open.
- Costs are 0.45 per round trip (spread 0.25 + slippage 0.10 × 2).
- A stop hit inside the day fills at the stop, or at the open if the price gapped through it.
- Results are shown for all trades, longs, shorts, and the first and second halves (split 12 May 2017).

## Results

| Strategy | Trades/yr | Win rate | Avg per trade | 95% range | Longs | Shorts |
|---|---|---|---|---|---|---|
| Turtle 20-day breakout, 10-day exit, 2 ATR stop | 7.7 | 35% | +0.16R | −0.12..+0.44 | +0.54R (p 0.01) | −0.26R |
| Turtle 55-day breakout, 20-day exit, 2 ATR stop | 4.0 | 36% | +0.48R | −0.18..+1.14 | +1.09R (p 0.02) | −0.23R |

| Strategy | Per year | Worst drop | Long side | Short side |
|---|---|---|---|---|
| Buy and hold (benchmark) | +8.7% | −45% | +8.4% | — |
| 50/200-day moving-average trend | +4.9% | −40% | +6.9% | −2.0% |
| 12-month momentum, monthly | +3.8% | −51% | +6.6% | −2.7% |

**Time of day (H1, 2020–2026):**
- No hour of the day showed a reliable direction.
- The 3 "best" hours chosen on the first half lost on that same half after costs (−$0.25 per trade per oz).
- On the second half they were flat (−$0.02, range −0.40..+0.37).

## Verdict

- **Trend following is the only family with a positive result, and only on the buy side.** Long trades made money in both breakout versions. Short trades lost in every trend method.
- The overall results are **not statistically proven** (p 0.08–0.14), and most of the edge comes from gold's long rise.
- **No rule beat simply holding gold** over these 19 years.
- Shorting gold has been the losing side in every method tested here.
- Time-of-day effects: none that survive costs.
- These are slow strategies: 4–8 trades a year, held 3–5 weeks. They are not scalping.
