# Gold Signal Bot (XAU/USD) – free, runs in the cloud, app on your iPhone

Analyses gold every 15 minutes and tells you **BUY / SELL / WAIT / NO TRADE** with entry, stop loss,
take profit and lot size. **It never trades.** You place trades yourself in the MetaTrader 5 iPhone app.

```
GitHub Actions (free, every ~15 min)                         Your iPhone
  ├─ gold prices  ← Twelve Data (free key)                     ├─ Home Screen app  ← GitHub Pages
  ├─ news dates   ← federalreserve.gov (+ events.yaml)         ├─ Telegram alerts
  ├─ analysis, risk, outcome tracking (Python)                 └─ MT5 app: you trade manually
  └─ publishes app + data (gh-pages) and sends Telegram alerts
```

Why not connected to the MT5 app? The iPhone MT5 app has no interface other apps can use, and the
MT5 Python connection only runs on Windows. Prices come from Twelve Data's XAU/USD spot feed instead,
which is close to, but not identical with, your broker's price. Check the spread in your MT5 app and set
`assumed_spread` in `config.yaml`.

---

## Setup (once, about 20 minutes, everything free)

**1. Free price key.** Sign up at <https://twelvedata.com> and copy your API key. The free plan
allows 800 requests/day; the bot uses about 4 per run (~380/day).

**2. Telegram alerts (optional but recommended).**
In Telegram, message **@BotFather** → `/newbot` → copy the *token*. Send your new bot any message.
Then message **@userinfobot** and copy your numeric *id*.

**3. GitHub project.** Create a free account at <https://github.com>, then a **new public repository**
(for example `gold-bot`). Upload this project's files to it. From a computer:
```
git remote add origin https://github.com/<you>/gold-bot.git
git push -u origin main
```
*Public is required for free scheduled runs and free Pages. No secrets are in the files; your
signals and the app page will be publicly viewable to anyone who finds the address.*

**4. Secrets.** Repository → *Settings → Secrets and variables → Actions → New repository secret*:
`TWELVEDATA_API_KEY`, and optionally `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.

**5. First run.** *Actions* tab → enable workflows if asked → **Gold signal bot** → *Run workflow*.
Wait for the green tick (about 1 minute).

**6. Turn on the app page.** *Settings → Pages* → Source: *Deploy from a branch* → Branch: **gh-pages** /
root → Save. After a minute your app is at `https://<you>.github.io/gold-bot/`.

**7. Install on iPhone.** Open that address in **Safari** → Share button → **Add to Home Screen**.

**8. Reliable 15-minute timer.** GitHub's own scheduler is "best effort": on this repository it ran only every
6–9 hours. A free <https://cron-job.org> job presses *Run workflow* every 15 minutes instead:
- Create a fine-grained token at *GitHub → Settings → Developer settings → Fine-grained tokens*: only this
  repository, **Actions: Read and write**, nothing else.
- In cron-job.org, create a job:
  - URL: `https://api.github.com/repos/<you>/<repo>/actions/workflows/bot.yml/dispatches`
  - Schedule: every 15 minutes. Method: `POST`. Body: `{"ref":"main"}`.
  - Headers: `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`,
    `Content-Type: application/json`, `User-Agent: gold-bot-timer`.
- A test run must return **204**. Turn on cron-job.org's failure e-mails.
- **The token expires.** Regenerate it before its date and paste the new one into the header.

GitHub's own schedule stays on as a backup. The app warns if the bot has not run for 40 minutes while the market is open.

**9. Backup prices (optional).** If Twelve Data fails, the bot can redo that run with prices from **iTick**
(free plan, personal use, no card): sign up at <https://itick.org>, copy the API token, and add it as the secret
`ITICK_API_KEY`. The backup is used only when Twelve Data fails, never mixed with it in one run; the app shows a
yellow banner when it was used. Its 4-hour candles are built from 1-hour candles, and its prices are rejected if
they are more than 3% from the last Twelve Data price (`backup_max_price_gap_pct`). Without the key nothing changes.
The iTick dashboard shows an **expiry date** for the free plan: press *Renew* before it, or the backup stops
(the bot keeps running on Twelve Data; the error says the iTick key was rejected). The backup is **off** since
16 Dec 2026 (`backup_source: none`); to use it again, renew the plan and set `backup_source: itick`. Tested Dec 2026: free plan
uses `api-free.itick.org`, returns at most 500 candles per request, prices matched Twelve Data within about $1.

**10. Privacy (recommended).** The app site is public. By default the published data leaves out your balance,
lot sizes and $ amounts (`publish_account_details: false`); they stay in Telegram and the phone calculator.
The bot's database (signal history) is also stored on the site. To encrypt it, add a secret **`STATE_KEY`**
(any long random text, e.g. from a password manager) under *Settings → Secrets and variables → Actions*.
Keep a copy: if the key is lost or changed, the run stops instead of silently starting an empty history
(delete `data/goldbot.db.enc` on the gh-pages branch to start fresh on purpose).

## Daily use

- **Today tab** (was "Signal"): the decision for the selected timeframe in a gold "hallmark" stamp, with six
  marks for the votes, then one panel of facts: the latest signal and its result, the next high-impact news,
  **system health** in one line, and each forward test's status. Tap a line to open its tab.
- **Signal details** on the same tab: the current verdict per timeframe (**H1** by default; M15 was switched off after research showed it
  loses after costs), with entry, SL, TP, lot size,
  the six votes behind it, and what would invalidate it.
  Under the plan, **Lot size for your account** takes your own balance and risk % (saved only on your phone)
  and gives the lot size, loss at stop and profit at target for that signal, including costs. If even the
  smallest lot would risk too much, it says so.
- **Still OK to enter?** While a signal is active, the Signal tab shows its planned entry, the **"don't enter
  above/below" limit** (entry plus 30% of the stop distance, `max_entry_chase_r`) and a verdict at the latest
  price: still inside the entry zone, too late, near the stop, or already at the stop/target. The Telegram signal
  includes the same limit, and one more alert is sent if price runs past it (`notify_too_late`). The app's price can
  be up to 15 minutes old, so compare the limit with the live price in MT5.
- **NO TRADE** means a valid setup exists but something forbids it: risk limit, margin, news window,
  spread, or daily limits. The reason is shown.
- **Telegram** pings you for new signals, take profit or stop loss reached, invalidations, news
  warnings, data problems, a daily summary and a **Sunday weekly report** (last week, forward test,
  next week's news). Each alert is sent once. A one-time "Gold bot connected" message confirms the setup.
- **Why no signal:** every closed candle is checked once and recorded with its verdict: signal, blocked by a
  rule, found too late, against the higher-timeframe trend, stopped by a safety filter, close call (one vote
  short, with the missing votes) or no setup. Today shows the last 24 hours in one line; under *Entry, stop &
  target* a table compares 24 hours with 7 days and lists the closest setups. The daily summary and Sunday report
  say the same in Telegram. Kept 60 days.
- **Account protection:** one state for the whole account on Today, in More and in the signal checklist:
  NORMAL, CAUTION (half a loss limit used, or one loss before the streak pause), MARGIN WARNING (the balance in
  `config.yaml` is too small for 0.01 lot – follow on demo), DAILY LOSS LIMIT, WEEKLY LOSS LIMIT
  (`weekly_max_loss_percent`, week starts Monday 00:00 UTC) or TRADING DISABLED (losing-streak pause). The limits
  stop new signals only; the bot never touches a trade. Telegram tells you when the state changes (`notify_protection`).
- **News dates and expiry reminders:** the Calendar tab shows how far ahead the bot knows each kind of news (Fed
  decisions, CPI, jobs report, PPI, PCE) with a link to the official schedule. Telegram warns once when a kind has
  less than 30 days of dates left, so you can copy the next ones into `events.yaml`. `expiry_reminders` in
  `config.yaml` lists dates when something runs out (e.g. the GitHub token used by cron-job.org); System
  health shows the days left and Telegram reminds you 30, 7 and 1 days before (`notify_reminders`).
- **Balances (Journal tab, saved on the phone only):** the **Bot paper account** starts from a balance, date and
  risk % you choose and updates by itself whenever a signal closes: lot size from the balance at that moment (your
  Broker check's contract and lot sizes if set), result = R × lots × planned loss per lot, so it compounds. Signals
  blocked by rules (news, daily limits) are ignored; signals the balance is too small for are skipped, or – if you
  choose – taken with 0.01 lot and flagged with the real risk %. **My real balance** = your starting balance plus the
  P/L of the trades you log. Today shows the paper balance in one line.
- **Journal tab:** log the trades you actually take in MT5: direction, lots, entry, exit and the P/L MT5 shows.
  It gives your real win rate, profit factor, drawdown and losing streak, split into "followed the bot" and
  "my own trades". It is stored **only on your phone** (browser storage), never uploaded. Use *Export*
  now and then to keep a backup file. Deleting Safari website data erases it. **Export spreadsheet (CSV)**
  saves the trades for Numbers or Excel (text that starts like a formula is kept as text). Breakdowns show trades,
  win rate and P/L by direction, month, weekday and (for trades linked to a signal) timeframe.
  Pick the **bot signal you followed** (signal numbers are shown in History) and the journal compares your trade
  with the plan: late or worse entries, winners closed before the take profit, exits past the stop loss, and your
  average R against the bot's R on the same signals.
- **More tab:** **System health** checks the bot's 15-minute schedule, the last run, price data age, the backup
  source, data checks, the news calendar and Telegram, each with a ✓ / ! / ✗. **Appearance**: Auto (follows the
  iPhone), Light or Dark, saved on the phone.
- Change settings by editing `config.yaml` on GitHub (the GitHub iPhone app works). The next run uses them.

## How a signal is decided

Six independent votes per direction (max 6). Each kind of evidence can vote only once:

| # | Vote | Rule |
|---|------|------|
| 1 | Trend | price > EMA20 > EMA50 > EMA200 (mirror for SELL) |
| 2 | Higher timeframe | M15→H1, H1→H4 agrees. **Opposing = hard block** |
| 3 | Momentum | MACD histogram above 0 and rising **and** RSI 50–70 (one vote; they are correlated) |
| 4 | Structure | fresh break of structure / change of character (last 3 candles) or confirmed chart-pattern breakout |
| 5 | Location | breakout of, retest of, or bounce with a rejection wick at a level touched ≥ 2 times; or a liquidity sweep |
| 6 | Trigger | a directional candle pattern (23 patterns, rules in `goldbot/patterns.py`) |

Score ≥ 5 → BUY/SELL · 4 → WAIT (moderate) · otherwise WAIT. Also blocked by abnormal volatility (a candle > 3 ATR),
by news windows (30 min before to 30 min after FOMC / CPI / jobs reports) and by stale data.
Only **closed** candles are used, and a signal is only issued if its candle closed in the last 20 minutes.

**Optional quality filters** (all off by default, in `config.yaml`): allowed `sessions`, minimum trend
strength `min_adx`, no chasing `max_extension_atr`, and `require_trend_vote`. A filtered setup shows as WAIT
with the reason. The Research backtest tests each filter alone and combined; switch one on only if it
improves the **final test** on unseen data. Any filter can make the *win rate* look higher on a small sample by luck.

**Risk:**
- **Stop:** beyond the nearest swing (kept between 1 and 3 ATR), otherwise 1.5 ATR.
- **Target:** 2× the stop distance.
- **Lot size:** (balance × 0.5%) ÷ loss per lot, where the loss includes spread, slippage and commission, rounded *down*.
- **Rejected when:** the smallest lot breaks the risk limit, margin is too high, the spread is too wide, or the daily loss / signal-count / losing-streak limit is reached.
- **Timing (New York time):**
  - No new trades in the last 2 hours before the Friday close, because of weekend gap risk.
  - No new trades in the 30 minutes before and after the daily 17:00–18:00 break, because spreads widen.
  - Settings: `weekend_block_minutes`, `rollover_block_minutes`.
- **Never:** martingale, enlarging positions to recover losses, or widening stops.

> **About the $26 account.** On a standard gold contract the smallest trade (0.01 lot) costs about $1 for every $1
> that gold moves. A typical $8–15 stop therefore risks $8–15, against a limit of $0.13, and the margin for
> 0.01 lot (~$37 at 1:100, checked with MT5) is above the whole balance. Expect **NO TRADE – RISK LIMIT
> EXCEEDED** on almost every setup. Those setups are still recorded and scored, so you can judge the strategy
> before risking money. A cent account or a larger balance would change this.

## Outcomes and statistics

Every signal is followed on 5-minute candles **from its entry time**:
- **WIN:** take profit is touched.
- **LOSS:** stop loss is touched. If SL and TP are both touched in the same candle, it counts as a loss.
- **EXPIRED:** neither is hit within 48 candles; closed at market.

Results are measured in **R**, multiples of the planned loss including costs. The Results tab shows win rate (with a 95% range),
expectancy (with a 95% range), profit factor, drawdown and losing streaks, broken down by timeframe, session, regime and
pattern. Fewer than 100 closed signals is too few to judge.

Every result also gets **one plain verdict** (`goldbot/statistics.py`):

| Verdict | Meaning |
|---|---|
| Insufficient data | fewer than 30 closed trades |
| Negative expectancy | the whole 95% range of the average R is below zero |
| Inconclusive | the 95% range includes zero – could be luck either way |
| Promising but unconfirmed | 95% range above zero, but under 100 trades or it fails the many-tests correction |
| Statistically supported positive expectancy | 95% range above zero on 100+ trades (and q < 0.05 when picked from many rules) |

"Could it be luck?" cards add: a **streak-aware 95% range** (block bootstrap – keeps clusters of wins and
losses together), a **Monte Carlo** of the next 100 trades (usual and bad-case drawdown, losing streak, chance
of ending below zero; only shown from 30 trades), **Benjamini–Hochberg q-values** when many rules were tested,
Sharpe/Sortino per trade, recovery factor and a **by-year** table. All with a fixed random seed, so the same
trades always give the same numbers. None of it predicts the future.

## Research (backtest, patterns, news) – from the iPhone

*Actions → Research (backtest, patterns, news) → Run workflow* (default: M15 and H1, 100,000 candles each, plus M5
for realistic fills, about 100 API requests). It also runs **automatically on the 1st of every month**. The long
analysis runs without blocking the 15-minute bot. Only the final publish step takes the bot's lock, and it adds the
results on top of the latest app data, so no live signal is ever overwritten.
It runs on GitHub and adds four sections to the app's **Results** tab:

1. **Backtest:** 17 strategy variants (targets, scores, stops, each quality filter alone and combined, and exit
   management: break-even after +1R, TP1/TP2/TP3 partial closes, ATR trailing stop). History is split in time order:
   60% train, 20% validation, 20% final test. The best variant is picked on validation only, then the
   **untouched final test** is reported once, with a verdict: *"Positive and statistically supported"* only if
   the whole 95% expectancy range is above zero.
   - **Realistic fills:** entry 5 minutes after the signal candle closes, on 5-minute candles (`goldbot/exits.py`);
     the stop level from the alert is kept, and a trade is skipped if price already ran to the stop.
   - **Walk-forward:** inside the first 80%, the choice is repeated on all earlier data and tested on the next
     block, four times; the combined out-of-sample result shows how the *selection procedure itself* performs.
   - **Entry delay test:** the same strategy entered 0, 5, 15 and 30 minutes after the alert.
   - **p-value:** chance of a result this good if the true edge were zero (one-sided; testing many variants
     makes some look significant by luck).
2. **Strategies, each alone** (`goldbot/setups.py`): EMA trend pullback, breakout and retest, liquidity sweep
   reversal, BOS continuation, CHoCH reversal, FVG retracement, order block rejection, support/resistance bounce,
   candle pattern at a level, momentum continuation, volatility squeeze breakout (Bollinger inside Keltner),
   range fade, previous-day high/low sweep, Asian range breakout in London. Each with and without the
   higher-timeframe filter. A setup is a *candidate* only if it is positive on both train and validation
   (>= 30 trades each); only candidates get a final-test result.
3. **Pattern research:** each of the 23 candle and 15 chart patterns as its own trade (1.5 ATR stop, 1:2, with costs),
   with and against the trend, by regime.
4. **News reactions:** gold's move 5 min to 24 h after each FOMC decision (and your `events.yaml` entries).

Treat a pattern or variant that looks great on a small sample as luck until the final test confirms it.

**Data cleaning:** some feeds publish flat candles while gold is closed. Candles entirely inside the weekend
close (Friday 17:00 to Sunday 18:00 New York time) and candles with impossible prices are removed before any
analysis, live or research. Market hours follow New York time, so daylight saving is handled.

## Forward test (tracking only)

Research found one candidate that was positive in all three historical periods but is **not proven**:
the **H1 volatility squeeze breakout** with the higher-timeframe filter (final test +0.19R per trade,
95% range −0.09 to +0.48, 91 trades; see `docs/research/`). The bot now records this setup live on new
data, with the same rules as the research, and follows each trade to its stop, target or expiry. It
**never sends alerts for it** and keeps it out of your signal history. The *Forward test* section of
the Results tab shows a progress bar towards 100 closed trades and a plain verdict, and the Sunday Telegram
report repeats it. Settings: `track_setups`, `track_timeframes`, `track_require_htf`.

**Promotion and demotion** (`goldbot/promotion.py`). Reaching 100 trades is not enough. Each forward test has a
status, recalculated every run:

| Status | Meaning |
|---|---|
| FORWARD TESTING | fewer than 30 closed trades |
| ON TRACK | no warning signs, not every requirement met yet |
| ELIGIBLE FOR REVIEW | every requirement passes – you decide; nothing switches on by itself |
| UNDER WATCH | average R at or below zero, or the last 30 trades below −0.25R (automatic downgrade) |
| DEMOTED | the whole 95% range is below zero |

Requirements: 100+ closed trades; streak-aware 95% range above zero; still positive with costs doubled; both
halves of the forward test positive; no market regime with 15+ trades losing more than 0.2R per trade; at least
half the backtest's average R. Every status change is kept with its date and alerted once in Telegram
(`notify_forward_status`). The live six-vote rules get the same health check ("SUPPORTED" instead of eligible).

Forward-test records are **immutable**: the database refuses edits to the original signal (setup, time,
regime, entry, stop, target, costs and the recorded conditions – votes, score, rule, session), refuses changes to a
closed result and refuses deletes. Only an open row receives its outcome, once.

A second candidate is tracked the same way since 11 Dec 2026: **Six-vote BUY (no chasing)**, i.e. the live
5/6 BUY only while price is within 1.5 ATR of EMA20, no SELLs. On H1 2020–2026 it made +0.44R per trade
(53% win, 92 trades) while the SELL side of the same rules lost, but it was chosen after comparing 34 results, so it
is likely optimistic (`docs/research/2026-12-11-h1-buy-vs-sell.md`). Live signals that match it carry a
**⭐ label** in Telegram and the app; nothing else about the signals changes.

**Scalping (M5) was tested and rejected** (Dec 2026, 18 months of M5 data): the six-vote strategy lost
−0.17R per trade on unseen data (95% range −0.34 to −0.005), and all 14 setups lost money in training.
Costs are about 8% of an M5 stop versus 2% on H1. See `docs/research/2026-12-07-m5-scalping.md`.

## News calendar

FOMC dates are read automatically from federalreserve.gov. The BLS site (CPI, jobs report) blocks automated
downloads, so those dates are copied by hand into `events.yaml` from <https://www.bls.gov/schedule/>.
The file currently holds CPI, jobs-report, PPI (BLS) and PCE / Personal Income and Outlays (bea.gov) dates up to
**December 2027**; add the next year's schedules before then. Other events can be added the same way.
Forecast/consensus numbers are not published by official sources, so "surprise" is not computed.

## Run on a computer (optional)

```
python -m venv .venv && .venv\Scripts\activate && pip install -r requirements.txt
python -m goldbot --demo          # synthetic prices, app at http://127.0.0.1:8000
python -m goldbot                 # real data (needs TWELVEDATA_API_KEY in .env)
python -m pytest                  # 122 tests
```
`data_source: mt5` also works on Windows with MetaTrader 5 (read-only; it never sends orders).

## Project layout

| Path | Purpose |
|---|---|
| `goldbot/datasource.py` | Twelve Data, MT5 (read-only), demo prices; closed-candle filter |
| `goldbot/indicators.py` | EMA 20/50/200, RSI, MACD, ATR, ADX, Bollinger, volume |
| `goldbot/patterns.py`, `chartpatterns.py` | 23 candle patterns, 15 chart patterns, each with written rules |
| `goldbot/structure.py` | swings, BOS/CHoCH, strong levels, breakout/retest, sweeps, FVG, order blocks, Fibonacci, range |
| `goldbot/signals.py` | six-vote scoring, higher-timeframe filter, invalidation |
| `goldbot/risk.py` | stops, sizing, costs, margin, all NO TRADE rules |
| `goldbot/events.py` | FOMC/BLS/manual calendar, news windows |
| `goldbot/evaluator.py`, `performance.py` | outcome rules, statistics with confidence ranges |
| `goldbot/statistics.py` | verdicts, block bootstrap, Monte Carlo, q-values, by-year |
| `goldbot/regime.py` | market regime label, volatility level, regime research helpers |
| `goldbot/votes.py` | six-vote overlap and remove-one-vote research |
| `goldbot/checklist.py` | execution status and pre-entry checklist |
| `goldbot/promotion.py` | forward-test promotion / demotion rules, live-rules health |
| `goldbot/broker.py` | broker spec and price-offset checks; optional read-only MT5 comparison |
| `goldbot/setups.py` | 14 independent strategy setups + gold context (previous day, Asian range, squeeze) |
| `goldbot/exits.py` | research exit models: fixed, break-even, TP1/2/3 partials, ATR trailing |
| `goldbot/engine.py` | one run: analyse → record → alert → evaluate → publish JSON |
| `goldbot/backtest.py`, `research.py` | walk-forward backtest, strategy comparison, pattern & news research |
| `goldbot/cloud.py`, `main.py` | GitHub run / local preview |
| `web/` | the iPhone app (static; reads `data/*.json`) |
| `.github/workflows/` | the 15-minute bot and the research button |

## Execution checklist (before you enter in MT5)

An alert is never an instruction to enter. Every active signal gets one **execution status** with the checks
behind it (`goldbot/checklist.py`), on the Signal tab and in Telegram. Worst first, the first that applies wins:

| Status | When |
|---|---|
| INVALIDATED | expired, invalidated (e.g. an opposite signal), or price already at/through the stop or target |
| NEWS RESTRICTION | inside a high-impact news window |
| NO TRADE | weekend-gap or daily rollover window |
| RISK LIMIT EXCEEDED | the smallest lot risks more than your limit, or the daily loss / losing-streak limit is hit |
| PRICE DISCREPANCY | the bot's price is stale or failed a data check |
| SPREAD TOO HIGH | spread above `max_spread_fraction_of_sl` × stop distance |
| ENTRY TOO LATE | price is past the entry limit (`max_entry_chase_r`); Telegram warns once |
| READY FOR MANUAL REVIEW | a new signal and every automatic check passes |
| ENTRY STILL VALID | an older signal still inside the entry zone, every automatic check passes |

The bot cannot see your broker's prices, so READY / STILL VALID come with MT5 checks: the MT5 price within
`max_price_discrepancy` (default $1) of the bot's price, the MT5 spread limit, the entry limit, and typing the stop
and target into the order. On the Signal tab you can type the MT5 Bid and Ask: the app re-checks spread, stop,
target, entry limit and (when the bot's price is under 5 minutes old) price discrepancy, on the phone only.

## Broker check (your broker vs the bot's prices)

The bot's prices come from Twelve Data, not from your broker. **More → Broker check** (saved on the phone only):

1. **Broker details**: copy the gold symbol's *Specification* from MT5 on the iPhone – contract size, smallest lot,
   lot step – and the typical spread (Ask minus Bid at a normal time). The app checks them against what the bot assumes
   (100 oz per lot, 0.01 lot = 1 oz, spread $0.25) and the lot calculator then uses your broker's figures.
2. **Compare prices**: right after a bot run, type MT5's Bid and Ask. After 5 comparisons the app knows whether your
   broker's quotes sit consistently above or below the bot's (median gap beyond `max_price_discrepancy` and steadier
   than the gap itself). If they do, every active signal also shows its **entry, limit, stop and target in your
   broker's prices**, and the "Check against MT5 now" box corrects for the gap.

Optional on a Windows PC with the MT5 terminal: `python -m goldbot.broker --symbol GOLD --samples 10 --every 60`
reads the same details and prices **read-only** (no order functions exist anywhere in the code – a test checks this)
and saves `research/broker_check.json`.

## Market regime

Every analysis labels the market (`goldbot/regime.py`, uses only closed candles, no look-ahead):

| Regime | Rule (checked in this order) |
|---|---|
| High volatility | ATR in the top 5% of the last 250 candles, or the candle's range > 3 ATR |
| Squeeze | Bollinger Bands (20, 2) inside Keltner Channels (EMA20 ± 1.5 ATR) |
| Trending up / down | ADX ≥ 25, +DI/−DI agree, price and EMA20 on the same side of EMA50 |
| Ranging | ADX < 20 |
| Mixed / changing | anything else |

The Signal tab shows the regime, what it means, the volatility level and how past signals did in it; the
Telegram alert adds one "Market:" line. The label is descriptive: it blocks signals only for regimes listed
in `block_regimes` in `config.yaml` (empty by default). `python -m goldbot.research regimes --tf H1` (also part of
the Research button) measures the live rules and the BUY candidate per regime. A regime may be blocked only
if it lost money on **both** train and validation with 30+ trades each; the final test then checks that rule once.

## Are the six votes independent?

`python -m goldbot.research votes --tf H1` (also part of the Research button) measures how often the votes
come together and re-runs the strategy with each vote removed (4 of the other 5). On H1 2020–2026 the six votes
are worth about **4.2 independent votes** in real setups (the EMA trend and higher-timeframe votes overlap
most), and removing any one vote made the results worse, so the rules are unchanged
(`docs/research/2026-12-16-vote-independence.md`).

## Data checks and cost stress test

Every run checks the candles it used: candles missing inside trading hours (weekend and the daily
17:00–18:00 New York break are expected), price jumps of more than 3 ATR between continuous candles, a price
that hasn't moved for 3 closed candles (stuck feed), candle times in the future (clock problem), H1 and H4
candles that don't equal the M5 / H1 candles inside them (Twelve Data matched exactly over 9,451 real hours,
so any difference is a bad download), and a live price more than 0.5% from the last closed candle. A market that
reopens more than 1 ATR from the last close shows as a note (about 4% of reopenings), not as a data error.
Problems show as a yellow banner; per-timeframe counts, the version and the last successful run are in *More → System*.
A stop that is gapped through (weekend, news) is recorded at the gap price, not the stop price, in both the
backtest and live tracking. The research adds a **cost stress test**: the same rules with spread and slippage
×1.5, ×2 and ×3 (Results → "If costs are higher").

## Limits (please read)

- No system is 100% accurate; losses can exceed planned risk because of gaps and slippage.
- No strategy edge has been demonstrated yet. Run the Research workflow on real data and read its verdict.
- Twelve Data prices can differ slightly from your broker's. Always check the price in MT5 before trading.
- GitHub's own schedule is unreliable (hours late), so the cron-job.org timer (setup step 8) does the 15-minute runs.
  If the app shows "The bot has not run…", check cron-job.org's history and the token's expiry date.
- The app page and signals are public (public repository). No passwords or keys are ever published.
