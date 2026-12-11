# H1 robustness check (12 Dec 2026)

Same trades as the earlier H1 research (Jan 2020 – Dec 2026, entry 5 minutes after the candle closes, M5 fills,
spread 0.25 + slippage 0.10, stop first when both are hit in one candle), run through the new
`goldbot/statistics.py`. No rules were changed or re-chosen for this note.

**Method:**
- The 95% range is a block bootstrap: 2,000 resamples of runs of consecutive trades, with a fixed seed.
- The Monte Carlo draws the next 100 trades from the past results, 2,000 times.
- The q-value for "BUY + no chasing" treats it as the best of the 34 comparisons made to find it. That is a conservative Benjamini–Hochberg bound.

## Results, 2020–2026

| Rules | Trades | Avg R | Streak-aware 95% range | Verdict |
|---|---|---|---|---|
| Default (score ≥ 5, 1:2, HTF filter), both directions | 336 | +0.10 | −0.03 .. +0.23 | Inconclusive |
| Default, BUY only | 199 | +0.17 | −0.01 .. +0.35 | Inconclusive |
| No chasing, both directions | 167 | +0.11 | −0.09 .. +0.33 | Inconclusive |
| **No chasing, BUY only (the candidate)** | 92 | +0.44 | **+0.13 .. +0.75**, q = 0.034 | **Promising but unconfirmed** (needs 100+ trades) |

Final test only (unseen, Aug 2025 – Dec 2026):

| Rules | Trades | Verdict |
|---|---|---|
| Default, both directions | 77 | Inconclusive (−0.18 .. +0.48) |
| No chasing, both directions | 34 | Inconclusive (−0.59 .. +0.33) |
| BUY + no chasing | 17 | Insufficient data |

## By year: the important new finding

| Year | Default, all | BUY + no chasing |
|---|---|---|
| 2020 | +3.4R (38 trades) | +0.5R (10) |
| 2021 | −1.1R (41) | −0.2R (9) |
| 2022 | −1.7R (54) | +8.1R (7) |
| 2023 | +6.5R (51) | +12.9R (19) |
| 2024 | +10.2R (42) | +13.1R (16) |
| 2025 | +16.3R (56) | +10.7R (23) |
| **2026** | **−1.3R (54)** | **−4.4R (8 trades, 1 win)** |

- Most of the profit came from 2023–2025, mostly up-trend years for gold.
- **2026 has been negative for every version**, including the candidate.
- The candidate's 2026 sample is too small (8 trades) to say it has stopped working. It is a reason for caution and no reason to switch alerts on.

## Monte Carlo of the next 100 trades, if the past repeats

| Rules | Usual drawdown | Bad case (95%) | Usual losing streak | Bad case | Chance of ending below zero |
|---|---|---|---|---|---|
| Default, all | 10.6R | 21.1R | 7 | 12 | 23% |
| BUY + no chasing | 6.0R | 10.0R | 5 | 8 | 0.1% |

The candidate's Monte Carlo assumes 2020–2026 repeats. It does not allow for 2026-style conditions lasting, and it does not allow for the selection bias of picking the best of 34 comparisons. Read it as "how bad the swings were in the past". It is not a forecast.

## Conclusion

- Nothing is "statistically supported" yet.
- The candidate stays in the forward test without alerts until it has 100+ live trades.
- Live alerts keep the existing six-vote rules, unchanged.
