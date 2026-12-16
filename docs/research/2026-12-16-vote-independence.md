# Are the six votes independent? (H1, Dec 2026)

**Data:** every analysed H1 candle, Jan 2020 – Dec 2026 (`python -m goldbot.research votes --tf H1`). Trades use the same method as the earlier research: entry 5 minutes after the candle closes, M5 fills, costs included.

**Rule, fixed before the results were seen:**
- A vote is called redundant only if removing it gives higher expectancy than the live rule on **both** train and validation, with at least 30 trades in each. Removing a vote means requiring 4 of the other 5 instead of 5 of 6.
- The final test is checked only for redundant votes.

## Overlap

"Effective independent votes" is the participation ratio of the correlation matrix: 6 means fully independent, 1 means all the same, and one exactly duplicated pair scores 4.5.

| | All candles | Setups with 4+ votes |
|---|---|---|
| Effective independent votes | 5.2 of 6 | **4.2 of 6** |
| Strongest pair | momentum + structure (+0.27) | **EMA trend + higher timeframe (+0.55)** |

- In real setups, **91% of EMA-trend votes also have the higher-timeframe vote**. These two mostly count the same thing, an established trend.
- The **trigger candle** is *negatively* related to the other votes (−0.34 to −0.42). Clean trigger candles tend to appear when trend, momentum and structure are not all lined up yet.
- How often each vote is on in setups with 4+ votes:

| Vote | On in setups with 4+ votes |
|---|---|
| Higher timeframe | 78% |
| EMA trend | 76% |
| Structure | 71% |
| Momentum | 69% |
| Location | 52% |
| Trigger | 34% |

## Remove one vote (need 4 of the other 5)

| Rule | Train | Validation | Final test | All |
|---|---|---|---|---|
| **All six, ≥ 5 of 6 (live)** | 189, +0.02R | 70, +0.25R | 77, +0.15R | 336, +0.10R |
| Without EMA trend | 277, −0.05R | 105, +0.18R | 107, +0.10R | 489, +0.04R |
| Without higher timeframe | 264, −0.08R | 95, +0.19R | 106, +0.04R | 465, +0.00R |
| Without momentum | 307, +0.01R | 114, +0.18R | 139, +0.20R | 560, +0.09R |
| Without structure | 310, −0.02R | 114, +0.26R | 127, +0.15R | 551, +0.08R |
| Without location | 346, −0.07R | 125, +0.12R | 147, +0.34R | 618, +0.07R |
| Without trigger candle | 432, −0.09R | 156, +0.04R | 186, +0.21R | 774, +0.01R |

All seven rules are "Inconclusive", and the q-values are 0.19 to 0.48.

**Redundant by the rule: none.**
- Removing any vote gives more trades but lower expectancy in the train period.
- Removing the higher-timeframe vote or the trigger candle hurts the most.
- Some final-test numbers are higher without a vote; "without location" reached +0.34R. That was not the pre-registered test, so treat it as noise until shown otherwise.

## What it means for you

- "5 of 6" is somewhat weaker evidence than it sounds, roughly 4 independent pieces of information rather than 6. This is mainly because the EMA trend and the higher-timeframe trend overlap.
- Even so, every vote earns its place: dropping any one makes the development-period results worse.
- **No change to the live rules.**
- A possible future study would merge the trend and higher-timeframe votes into one "trend" vote and add a genuinely different one. Any such change would need its own test and a forward test.
