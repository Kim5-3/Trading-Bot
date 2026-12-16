# Technical audit – Gold Signal Bot – 11 Dec 2026

Scope: every Python module in `goldbot/`, `config.yaml`, `events.yaml`, both workflows, `web/`, the tests and the published
data on `gh-pages`. Claims below were checked in the source, not taken from the README.

**Baseline:**
- 69 tests pass (`python -m pytest`).
- About 6,400 lines in 20 Python modules, a 590-line PWA (installable web app), and 2 workflows.
- There is no root `main.py`; local entry points are `goldbot/main.py` and `goldbot/cloud.py`.
- Uncommitted at audit time: the "Six-vote BUY (no chasing)" forward test and its ⭐ label, plus two research notes.

## 1. Existing functionality (verified)

| Area | Implementation | Tests |
|---|---|---|
| Data | Twelve Data REST: retry, HTTP 429 wait, weekend/invalid-OHLC/duplicate cleaning (`datasource.py`) | test_engine (parsing, cleaning) |
| Data backup | iTick, used only when the primary fails; whole run redone on backup, never mixed; 3% price-gap guard (`datasource.py`, `engine.py`) | 5 tests in test_engine |
| Read-only MT5 | `MT5Source`, Windows only; no order functions referenced anywhere | — |
| Closed candles | `closed_only()` drops the forming candle; live signals only within `max_signal_delay_minutes` of the close | test_engine |
| Six votes | trend, HTF, momentum, structure, location, trigger; HTF opposite = hard block; abnormal range = block (`signals.py`) | test_analysis |
| Risk | lot size floored to step, costs in loss per lot, margin check, daily loss, streak, max signals/day, NO TRADE states (`risk.py`, `engine.py`) | test_risk_eval |
| Timing | weekend block (Fri close − 120 min), rollover ± 30 min, New York time with DST (`risk.time_block`) | test_risk_eval |
| News | FOMC auto-download; CPI/NFP/PPI/PCE from official schedules in `events.yaml`; ± 30 min block (`events.py`) | test_risk_eval |
| Entry check | entry limit (0.3 R), "still OK to enter?", one "too late" alert (`risk.entry_check`) | test_risk_eval, test_engine |
| Outcomes | M5 candles after entry; SL first if both hit in one candle; expiry at market (`evaluator.py`) | test_risk_eval |
| Backtest | 60/20/20 split, variant choice on validation only, walk-forward, 5-min entry delay on M5, costs, SL first (`backtest.py`, `exits.py`) | test_engine (no look-ahead), test_exits |
| Research | compare, 14 setups, patterns, events, history download, cache (`research.py`), monthly workflow with separate compute/publish jobs | partial |
| Forward test | separate `tracked` table, no alerts, verdict and progress (`engine._track`) | test_engine |
| Alerts | Telegram, every alert keyed by `alert_once` (no duplicates) | test_engine |
| Publishing | atomic temp-file and rename (`engine.write_json`); both workflows share the `gold-bot` concurrency group | — |
| App | Signal, History, Results, Calendar, Journal (phone-only), More; strict CSP, no inline scripts or styles | node parse only |

## 2. Confirmed issues

| # | Severity | Issue | Where |
|---|---|---|---|
| 1 | Medium | **Gaps through the stop fill at the stop price**, not at the worse open. Backtest and live outcome tracking are both slightly optimistic after weekend or news gaps. | `exits.simulate_exit`, `evaluator.evaluate` |
| 2 | Medium | **Account balance and risk settings are published** in the public `status.json` (`account`, `settings`). The GitHub Pages site is public. | `engine._analyse`, `engine.run_once` |
| 3 | Medium | **Expectancy intervals and p-values assume independent trades** (normal approximation). There is no block bootstrap, no Monte Carlo drawdown, and no multiple-testing correction inside the research pipeline (it was applied by hand in the 11 Dec notes). | `performance.stats`, `research.cmd_strategies` |
| 4 | Low | No spread or slippage **sensitivity** test, and no per-year or per-regime breakdown in the published research. | `backtest.compare` |
| 5 | Low | The data layer does not detect **missing candles inside trading hours** or **abnormal price jumps** between candles. Duplicates, ordering, weekend and impossible OHLC are handled. | `datasource.clean_candles` |
| 6 | Low | `evaluator` checks SL/TP on the still-forming M5 candle. This is correct for touches, but the expiry close uses closed candles only. Documented; no change needed. | `evaluator.py` |
| 7 | Low | `status.json` has no app/system version or "last successful run" field separate from `updated_at`. | `engine.run_once` |
| 8 | Info | The live tracker previously ignored the weekend/rollover blocks that the research applied. **Fixed** in the uncommitted change. | `engine._track` |
| 9 | Info | A setup name containing a comma would break the YAML list and stop the bot. **Fixed** (renamed); a test now loads the real `config.yaml`. | `config.yaml`, tests |

## 3. Look-ahead and leakage review

- **Swings, levels, BOS/CHoCH and chart patterns** need K=3 bars to the right and are computed only on the slice up to the decision bar. The last candle is excluded from swing search. Result: **no look-ahead**, guarded by `test_backtest_has_no_lookahead`.
- **HTF in the backtest:** only HTF candles whose close time ≤ the bar's close (`searchsorted` on close times). Result: no leakage.
- **Fair value gaps** use `l[i+1:]` only inside the analysed slice. Result: no leakage.
- **Indicators:** EMA, Wilder smoothing and rolling windows only use past bars.
  - The backtest computes them once on the full history.
  - Live computes them on the last 1,000 bars.
  - EMA200 warm-up differs by a negligible amount (documented `MIN_BARS`).
- **Analysis windows:** structure uses the last 200 bars and chart patterns the last 150, both live and in the backtest (the backtest passes 261 bars). Result: consistent.
- **Selection leakage:** 11 Dec candidates were chosen after comparing many results. They are labelled as candidates and kept out of live signals (forward test only).

## 4. Statistical weaknesses

- Trades overlap in time and cluster by regime, so they are not independent. The normal-approximation interval is too narrow.
- With 14 setups × 2 filter options × 3 timeframes, false positives are expected. A Benjamini–Hochberg (false discovery rate) step should be part of the pipeline.
- Final-test samples are small: H1 BUY + no chasing has only 17 trades. Verdicts should state "insufficient data" automatically below a threshold.

## 5. Security review

- **Secrets:** only in GitHub Secrets and the local `.env`, which is git-ignored. They are not in the frontend, the published JSON or the logs; error messages strip URLs with keys.
- **Workflows:** `contents: write`, which is needed to push `gh-pages`. Nothing broader.
- **Published data:** the account balance and risk settings are public (issue 2). The journal and calculator inputs stay in phone storage only.
- **Limitations of a static PWA:** settings editing and research triggering from the app would need a GitHub token stored in the browser. That is a security risk, so it is not recommended. Use `config.yaml` and the GitHub app instead.

## 6. Feasibility limits (free infrastructure, iPhone MT5)

- **iPhone MT5 has no public API.** Broker prices can only be compared live on Windows with the MT5 terminal (read-only). On iPhone this becomes a manual checklist.
- **Win probabilities** must not be shown: no calibrated probability model exists, and a 5/6 score is not 83%.
- **Tick-level fills** are not available. M5 is the finest history used for exits.

## 7. Prioritised upgrade plan

1. **Correctness and privacy:** gap fills (issue 1), remove the balance from public JSON (2), version and last-success fields (7), missing-candle and price-jump checks (5).
2. **Statistics module:** block bootstrap, Monte Carlo drawdown and losing streaks, verdict categories, Benjamini–Hochberg in strategies research, per-year and per-session breakdowns, cost sensitivity (issues 3 and 4).
3. **Regime engine:** explicit rules and confidence, measured out-of-sample as a filter before any live use.
4. **Vote correlation study:** measure overlap between votes (trend vs HTF, structure vs location) before changing the score.
5. **Execution checklist statuses** in the app and Telegram (READY FOR MANUAL REVIEW, ENTRY TOO LATE and so on), plus regime and expiry.
6. **Forward-test promotion and demotion rules.**
7. **App upgrade:** dashboard, system health, light/dark mode, journal CSV export and breakdowns.
8. **Broker validation:** MT5 read-only comparison on Windows; manual checklist on iPhone.

## 8. Progress

**Step 1 – done 11 Dec 2026** (tests: 78 pass)

| Issue | Fix | Code | Test |
|---|---|---|---|
| 1 Gap fills | A stop gapped through fills at the candle open (backtest and live) | `exits.py`, `evaluator.py` | `test_gap_through_stop_fills_at_the_open`, `test_live_evaluator_gap_exit_price` |
| 2 Public account data | Balance, lots and $ fields removed from all published JSON (`publish_account_details: false`) | `engine._private` | `test_public_json_hides_account_details` |
| 2b Public database | Optional AES-256 encryption of `goldbot.db` and its backups with the `STATE_KEY` secret; the run stops if the key is missing or wrong | `.github/workflows/bot.yml` | Shell round trip tested locally (correct key, wrong key, missing key) |
| 4 Cost sensitivity | Spread and slippage ×1, 1.5, 2, 3 in the research report and the app | `backtest.compare` (`COST_TEST`) | `test_cost_stress_multiplier_lowers_results` |
| 5 Data quality | Missing candles in trading hours and price jumps > 3 ATR, shown in banners and More → System | `quality.py`, `markethours.py` | `tests/test_quality.py` |
| 7 Version and last success | `version`, `last_success_at` in `status.json` | `engine._finish` | `test_status_has_quality_version_and_last_success` |

**H1 cost stress test (train + validation + test, 2020–2026):**

| Costs | Default rules | BUY + no chasing |
|---|---|---|
| ×1 | +0.10R | +0.44R |
| ×3 | +0.03R | +0.32R, range +0.05..+0.58 |

**Step 2 – statistics module, done 12 Dec 2026** (tests: 84 pass)

| Item | Where |
|---|---|
| Verdict categories (Insufficient / Negative / Inconclusive / Promising but unconfirmed / Statistically supported) | `statistics.verdict`, in every `stats()` result |
| Block bootstrap 95% range for average R (block ≈ n^⅓, fixed seed) | `statistics.block_bootstrap_ci` |
| Monte Carlo of the next 100 trades: drawdown, losing streak, chance negative (from 30 trades) | `statistics.monte_carlo` |
| Benjamini–Hochberg q-values: research variants (validation) and strategy combinations | `backtest.compare`, `research.cmd_strategies` |
| Sharpe / Sortino per trade, recovery factor, by-year | `statistics.ratios`, `statistics.by_year` |
| Shown in the app: final test, walk-forward, live signals, forward test | Results tab, "could it be luck?" cards |

Real H1 results (see `docs/research/2026-12-12-robustness.md`): the default rules and the whole "no chasing"
variant are **Inconclusive**; BUY + no chasing is **Promising but unconfirmed** (92 trades, streak-aware range
+0.13..+0.75R, q ≈ 0.03 after 34 comparisons) – **but 2026 was negative for every version**, including the candidate.

**Step 3 – regime engine, done 16 Dec 2026** (tests: 92 pass)

| Item | Where |
|---|---|
| Regime per candle: high volatility, squeeze, trending up/down, ranging, mixed; volatility level; no look-ahead | `regime.py` (`add_regime`, fast `describe` for live, tested equal) |
| Shown on the Signal tab (meaning + past results in that regime), in Telegram and in Results | `web/app.js`, `notifier.py` |
| Research per regime with a pre-registered block rule (lost on train AND validation, 30+ trades each) | `research regimes`, Research workflow |
| Optional `block_regimes` filter (empty) | `config.yaml`, `signals.quality_filters` |

Result (`docs/research/2026-12-16-regimes.md`): no regime meets the block rule, so nothing is blocked.

**Step 4 – vote independence study, done 16 Dec 2026** (tests: 97 pass)

| Item | Where |
|---|---|
| Vote vectors, overlap (phi, P(B given A)), effective independent votes | `votes.py` |
| Remove-one-vote backtests with a pre-registered redundancy rule, q-values | `research votes`, Research workflow |
| Results tab section "Six votes · are they independent?" | `web/app.js` |

Result (`docs/research/2026-12-16-vote-independence.md`): in real setups the six votes are worth about 4.2
independent votes (EMA trend and higher timeframe overlap most); no vote is redundant, so the live rules are unchanged.

**Step 5 – execution checklist statuses, done 16 Dec 2026** (tests: 104 pass)

| Item | Where |
|---|---|
| Nine statuses (READY FOR MANUAL REVIEW, ENTRY STILL VALID, ENTRY TOO LATE, PRICE DISCREPANCY, SPREAD TOO HIGH, NEWS RESTRICTION, RISK LIMIT EXCEEDED, INVALIDATED, NO TRADE) with fixed priority | `checklist.evaluate` |
| Checklist per active signal: expiry, invalidation, news, timing, risk, data, spread, entry zone, regime, MT5 manual checks | `status.json` → `timeframes.<tf>.execution` |
| Telegram: status line and "check in MT5" list on new alerts; "ENTRY TOO LATE" alert | `notifier.format_signal`, `engine._active_signals` |
| Signal tab: status, checklist, MT5 Bid/Ask check on the phone (nothing sent) | `web/app.js` |
| `max_price_discrepancy` setting (USD, default 1.0) | `config.yaml` |

The data-quality check now runs before the checklist, so a failed check on the signal's timeframe shows as PRICE DISCREPANCY.

**Step 6 – forward-test promotion and demotion, done 16 Dec 2026** (tests: 117 pass)

| Item | Where |
|---|---|
| Statuses FORWARD TESTING / ON TRACK / ELIGIBLE FOR REVIEW / UNDER WATCH / DEMOTED, recalculated every run | `promotion.assess` |
| Six promotion requirements (sample, streak-aware edge, doubled costs, stability, regimes, backtest agreement); 100 trades alone is never enough | `promotion.assess` |
| Automatic downgrade, status history, one Telegram alert per change; never enables alerts by itself | `engine._promotion` |
| Same health check for the live six-vote rules ("SUPPORTED") | `tracking.json` → `live_rules` |
| Immutable forward-test records: SQLite triggers block edits to the original signal, changes to closed results and deletes; signal conditions recorded | `db.py`, `engine._track` |
| Results tab: status, requirement checklist, history | `web/app.js` |

**Step 7 – app upgrade, done 16 Dec 2026** (tests: 117 pass; screenshots checked in both themes)

| Item | Where |
|---|---|
| Today dashboard: decision hallmark (iOS serif, six vote marks), latest signal, next news, system health line, forward-test statuses | `web/app.js` `renderToday`, `web/style.css` |
| System health checklist: schedule, last run, price data, backup, data checks, news calendar, Telegram | `health()`, More tab |
| Light / dark / auto theme via colour tokens; meta theme-color follows | `applyTheme`, `style.css` |
| Journal CSV export (formula-safe text) and breakdowns by direction, month, weekday, timeframe | `jCsv`, `jBreakdown` |
| Negative amounts shown as −$12.40 | `money()` |

No external fonts or scripts: the strict Content-Security-Policy is unchanged.

**Step 8 – broker validation, done 16 Dec 2026** (tests: 122 pass)

| Item | Where |
|---|---|
| Broker spec checks: contract size, smallest lot and step, typical spread vs the research | `broker.validate_spec`, app `bValidate` (same rules, cross-checked) |
| Price offset from MT5 Bid/Ask vs the bot's price (5+ samples, median, interquartile range) | `broker.offset_stats`, app `bOffset` |
| Lot calculator uses the broker's contract size and lot sizes; signal levels shown in broker prices when the offset is consistent; MT5 check corrects for it | `web/app.js` |
| Optional read-only Windows comparison (`python -m goldbot.broker`); not run on this machine at the user's request | `broker.py` |
| Safety test: no MT5 order or position function anywhere in `goldbot/` or `web/` | `test_no_order_functions_anywhere` |

All eight steps of the upgrade plan are done.

**Extras after the plan, 16 Dec 2026** (tests: 152 pass)

| Item | Where |
|---|---|
| Account protection state (NORMAL / CAUTION / MARGIN WARNING / DAILY LOSS LIMIT / WEEKLY LOSS LIMIT / TRADING DISABLED), new weekly loss limit, Telegram alert on change | `goldbot/protection.py`, `engine._protection`, `NO_TRADE_WEEKLY` |
| News calendar coverage per kind of news with official sources; 30-day warning in System health and Telegram | `events.coverage`, `engine._calendar_reminders`, Calendar tab |
| Expiry reminders (30, 7, 1 days and after) for plans and tokens listed in `config.yaml` | `goldbot/reminders.py`, `engine._expiry_reminders` |
| Why no signal: one verdict per checked candle (60 days), in status, Today, the daily summary and the Sunday report | `goldbot/diary.py`, `db.candle_log` |
| More data checks: stuck price, future candle times, reopening gap (note), H1/H4 vs the candles inside them, live price vs last candle | `quality.check`, `quality.cross_check`, `quality.quote_check` |
