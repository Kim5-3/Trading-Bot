# Stage 1 Audit – Gold AI Trading Bot

**Date:** 2026-11-30  **Scope:** every file in the project (excluding `.venv/`) – 20 source files, 2,332 lines.
**Method:** source reading plus targeted experiments run on 2026-11-30 (results quoted below). No code was changed for this audit.

> **Limitation of the evidence.** No real market data has been tested yet. All experiments used the synthetic
> `DemoSource`. They prove how the code *behaves*, but say nothing about strategy *profitability*.
> Every win-rate number seen so far is meaningless and none is reported here as a result.

---

## 0. Project state at a glance

| Item | Verified state |
|---|---|
| Automatic trading | **None.** No `order_send`, `order_check` or `order_calc_*` anywhere in `goldbot/` (grep). |
| MT5 terminal | Installed at `C:\Program Files\MetaTrader 5\terminal64.exe`. **The bot has never been run against it.** |
| Data source in use | `demo` (synthetic prices) – `config.yaml` |
| Database | `data/goldbot.db` exists, **0 signals, 0 saved settings** |
| Tests | 20 tests, all passing (last run in this session) |
| Version control | `git init` done, **nothing committed** |

---

## 1. Existing features (verified in source)

| Area | What exists | Where |
|---|---|---|
| MT5 connection | `initialize` (optional login/server/path), symbol select, candles via `copy_rates_from_pos`, tick, symbol spec (incl. `trade_tick_value_loss`), balance, currency; broker-time→UTC auto-detection | `datasource.py:48-136` |
| Demo data | Deterministic synthetic XAU-like prices, all timeframes | `datasource.py:139-221` |
| Indicators | EMA 20/50/200, RSI 14 (Wilder), MACD 12/26/9, ATR 14 (Wilder) – custom pandas | `indicators.py` |
| Candle patterns | 6 only: bullish/bearish engulfing, hammer, shooting star, bullish/bearish pin bar, doji | `patterns.py` |
| Market structure | Fractal swings (k=3), HH/HL vs LH/LL trend from last 2 swings, clustered S/R levels, breakout, false breakout, momentum (10-bar move in ATRs) | `structure.py` |
| Signal scoring | 6-point score exactly per your original spec; BUY/SELL ≥5, "moderate" WAIT at 4 | `signals.py` |
| Risk | Entry (ask/bid), ATR-based SL, TP = R × SL, lot sizing floored to broker step, min-lot check → NO TRADE, spread check, daily-loss check, sanity validation | `risk.py` |
| Outcome tracking | WIN/LOSS/EXPIRED, spread-aware for SELL, same-candle SL+TP = LOSS | `evaluator.py` |
| Statistics | count, win rate, avg R, total R, max drawdown (R), by timeframe/trend/score/direction | `performance.py` |
| Live loop | per-timeframe analysis on **closed candles only**, duplicate prevention (DB UNIQUE + one open signal per direction/TF), stale-quote and stale-candle detection, reconnect attempt each cycle, daily summary | `engine.py` |
| Backtest | Walk-forward bar-by-bar replay with the *same* signal/risk/evaluator code; CSV import/export | `backtest.py` |
| Storage | SQLite: signals table (with indicators/reasons/patterns JSON), settings table | `db.py` |
| API | Password login → HMAC-signed 7-day token, login rate-limit, security headers, status/signals/performance/settings endpoints, atomic settings validation, docs disabled | `api.py` |
| Dashboard | Login, Signal / History / Results / Settings tabs, timeframe chips, demo & stale banners, Home-Screen manifest | `web/` |
| Notifications | Telegram (new signal, blocked setup, SL/TP hit, connection change, daily summary); logs only if not configured | `notifier.py`, `engine.py` |
| Secrets | `.env` (gitignored), never sent to frontend | `.gitignore`, `config.py` |

---

## 2. Missing features (vs. your master prompt)

| Prompt section | Missing |
|---|---|
| §3 Candles | 17 of the 23 requested patterns: inverted hammer, morning/evening star, three white soldiers/black crows, piercing line, dark cloud cover, harami ×2, tweezer top/bottom, dragonfly/gravestone doji, hanging man, spinning top, inside bar, outside bar |
| §3 Chart patterns | **All 15** (H&S, double/triple tops/bottoms, triangles, wedges, flags, rectangle, cup & handle) |
| §3 Price action | BOS, CHoCH, market-structure shift, supply/demand zones, breakout-retest, liquidity sweeps, equal highs/lows, FVGs, order blocks, Fibonacci, trendlines, range detection |
| §3 Per-pattern stats | No per-pattern occurrence count / win rate / R / by-timeframe / by-regime tracking |
| §4 Indicators | EMA 9/100, SMA 50/200, ADX, Supertrend, Ichimoku, Stochastic, CCI, Williams %R, Bollinger, Keltner, historical volatility, all volume measures (tick volume is downloaded but unused) |
| §5 Multi-timeframe | **None.** Each timeframe is scored independently; M15 can say BUY while H1 says SELL and both get recorded. D1 not supported. |
| §6 Historical data | No candle history stored locally (fetched fresh each cycle). No economic-data collection at all. |
| §7 News/event risk | **None** – no calendar, no no-trade windows, no spread-spike or abnormal-volatility detection. |
| §8 ML | None (correctly – there is no validated dataset yet). |
| §9 Signal content | Missing: entry *zone*, higher-TF direction, event warnings, explicit invalidation conditions. **NO TRADE is not a top-level output** – the card says "BUY" in green with "NO TRADE" underneath. |
| §10 Risk | Commission, slippage allowance, margin check, `order_calc_profit` cross-check, account-currency check, max consecutive losses, max signals/day, aggregate open-risk from manually entered positions |
| §11 Backtest | Commission, slippage, swap; profit factor, expectancy in $, avg win/loss, consecutive losses, session/event/regime breakdowns; **train / validation / untouched out-of-sample split**; confidence intervals; multiple-testing control |
| §12 Strategy comparison | None |
| §13 Dashboard | 6 of 10 screens missing: backtest results, strategy performance, risk management, economic calendar, pattern analysis, system logs |
| §14 Notifications | Invalidated signals, economic events, high spread, abnormal volatility. No web push (Telegram only). |
| §15 Reliability | Database backups, health endpoint, PostgreSQL option |

---

## 3. Incorrect or unreliable implementations

Severity: **High** = can produce wrong signals or wrong statistics. **Medium** = misleading or fragile. **Low** = cosmetic or edge case.

| # | Sev | Finding | Evidence |
|---|---|---|---|
| 3.1 | **High** | **Late entries are scored as if they were on time.** A signal is created whenever the last *closed* candle qualifies, even if that candle closed up to 2×TF+5 min ago (e.g. the engine is started 3 h into an H4 candle). Entry is the *current* tick, but outcome evaluation starts at the beginning of the forming candle, so price moves that happened **before** the entry can count as a WIN or LOSS. | `engine.py:99` (allows old candles), `engine.py:130` (`df.time > candle_time` includes pre-entry part of the forming candle) |
| 3.2 | **High** | **The S/R point is almost always available.** "Breakout" means closing through *any* clustered swing level from the last 200 bars, and "near support" accepts anything within 1 ATR. Measured: the S/R point fired on **33%** (bull) / **36%** (bear) of bars and a "breakout" on **22%** of bars. A confirmation that is true a third of the time confirms little. | experiment [3]; `structure.py:73-82`, `signals.py:85-97` |
| 3.3 | **High** | **The score double-counts the same information.** EMA alignment (2 pts), RSI > 50 (1 pt) and MACD (1 pt) are all trend/momentum measures. Measured correlation between EMA-bull and RSI-bull states: **0.58**. In practice 4 of the 6 points are one vote counted several times. | experiment [4] (synthetic data – re-measure on real data in Stage 3) |
| 3.4 | **High** | **The backtest has no costs except spread, and no out-of-sample split.** No commission, slippage or swap; one continuous run, so any parameter change made after looking at it is in-sample. | `backtest.py:25-60` |
| 3.5 | Medium | **No multi-timeframe filter** (see §2) – conflicting signals on different timeframes are both issued. | `engine.py` loop over `s.timeframes` |
| 3.6 | Medium | **SL ignores market structure.** SL = 1.5×ATR from entry regardless of where the swing low/high is, so stops can sit just inside an obvious level. | `risk.py:56-61` |
| 3.7 | Medium | **`is_connected()` does not check the broker connection.** `terminal_info() is not None` is true even when the terminal has lost its connection to the trade server; `terminal_info().connected` is the right field. Stale-quote detection catches this only after 5 minutes. | `datasource.py:83` |
| 3.8 | Medium | **Daily-loss limit uses hypothetical outcomes.** It counts losses of signals the user may never have taken, on a UTC day, so it can block signals for a reason unrelated to the real account. | `engine.py:143-147` |
| 3.9 | Medium | **Expiry counts the forming candle.** A signal can "expire" on a candle that has not closed. | `evaluator.py:33-43` with `engine.py:130` |
| 3.10 | Medium | **Login lockout is global behind Tailscale.** `tailscale serve` proxies every request from `127.0.0.1`, so 10 wrong tries from anywhere lock *you* out for 15 min. This is what happened to you earlier today. | `api.py:72-79` |
| 3.11 | Low | **Live vs backtest indicator drift.** Live uses a 500-candle window, backtest uses full history, so EMA200 differs (measured median $0.44, max $0.82). This changed the decision on **1 of 600** bars. Small, but it is a source of live/backtest mismatch. | experiment [1] |
| 3.12 | Low | **RSI of a flat series returns 100** (it should be undefined or 50). | experiment [2]; `indicators.py:19` |
| 3.13 | Low | "Trend" combines EMA and structure in a confusing way. | `signals.py:113-117` |
| 3.14 | Low | The daily summary can be sent twice if the server restarts during the summary hour (state is in memory only). | `engine.py:30,163-165` |
| 3.15 | Low | After an error, the dashboard keeps showing the last analysis (possibly BUY/SELL) under an error banner. | `engine.py:_set_health` keeps `timeframes` |
| 3.16 | Low | Stale-data alerts fire every weekend close and reopen (noise). | `engine.py:_set_health` |
| 3.17 | Low | `apple-touch-icon` is an SVG; iOS ignores it, so the Home Screen icon is a page snapshot. | `web/index.html:13` |

---

## 4. Duplicate or unnecessary code

- Hammer and bullish pin bar overlap in definition (measured co-firing 0% on demo data, but both feed the same single pattern point, so this is harmless rather than wrong).
- `MAX_SCORE` (`signals.py:15`) and `log` (`datasource.py:19`) are defined but unused.
- `engine.py` imports the private `_stats` from `performance.py`; it should be a public function.
- No duplicated modules. The evaluator and risk planner are already shared between the live engine and the backtest, which is good and should stay that way.

---

## 5. Security review

| Check | Status |
|---|---|
| Broker / Telegram secrets in frontend | ✅ none; server-side `.env` only, gitignored |
| API authentication | ✅ every `/api/*` route except login requires a signed token |
| Password storage | ⚠️ plaintext in `.env` (acceptable for a single user on your own machine; hashing would protect against `.env` leaks) |
| Token revocation | ⚠️ logout only deletes the token in the browser; a stolen token works for 7 days. Changing `SECRET_KEY` is the only kill switch. |
| Token storage | ⚠️ `localStorage` (`app.js:33`) – readable by any injected script. Output is escaped via `esc()`, but there is **no Content-Security-Policy** header. |
| Brute force | ⚠️ rate limit exists, but is global behind a proxy (3.10), and `time.sleep(1)` holds a server worker thread per failed attempt |
| HTTPS | ⚠️ not built in; relies on Tailscale (documented). Binding to `127.0.0.1` by default is correct. |
| Input validation | ✅ settings validated on a copy and applied all-or-nothing; tested |
| Database backups | ❌ none |
| Order execution | ✅ impossible – no trading calls in code |

---

## 6. Performance

There are no real problems at the current scale. One cycle downloads 500 candles × 2 timeframes and recomputes everything in well under a second. The backtest takes ~10 s for 3,000 H1 bars because structure is recomputed every bar. Adding 15 chart patterns, more indicators and per-pattern statistics will multiply this, so the backtest should pre-compute indicators and features once (vectorised) before Stage 7.

---

## 7. Things you should know before Stage 2+

1. **The $26 / 0.5% rule makes almost every setup untradeable on standard gold contracts.** At 0.01 lot (1 oz), $1 of price movement is ~$1. Your $0.13 budget allows a stop only ~13 cents away, which is about one spread. The backtest so far: **0 of 39** setups were tradable. This does not stop the research work, but it means the system will show **NO TRADE** almost always until the account, the broker (cent account or 0.001-lot minimum) or the risk rule changes. Stage 2 will read your broker's actual minimum lot.
2. **"Win rate above 50%" and "1:2 reward-to-risk" pull against each other.** With 1:2, break-even is a win rate of 33%. Strategies that win > 50% usually do it with smaller targets (e.g. 1:1 or below). The prompt itself says not to chase win rate at the expense of expectancy. I suggest **positive expectancy after costs** as the primary goal and win rate as secondary. This needs your decision before Stage 7.
3. **Testing ~45 patterns × 20 indicators × 6 timeframes is a multiple-testing trap.** Some combinations will look excellent purely by chance. Plan: fix the list of candidate strategies **before** looking at the out-of-sample data, keep a final untouched test period, and report confidence intervals. Expect most patterns to show **no** reliable edge on gold; that is a normal research result, not a failure.
4. **Economic data: what is and isn't freely available.** Release dates, times and actual values are available from official sources (BLS, BEA, Federal Reserve). Point-in-time (first-release) values are in ALFRED, the archival version of FRED. **Consensus forecasts are generally not published by official sources.** They come from commercial vendors, and scraping calendar websites may break their terms. Without forecasts, "surprise" (actual − forecast) cannot be computed. I will confirm what is reachable in Stage 4 and will not invent values.
5. **MT5 history depth is limited by the broker and by the terminal's "Max bars in chart" setting.** M5 history is often only months, not years. That limits how many trades a backtest can contain, and so how confident any win-rate claim can be. Stage 2 measures this.

---

## 8. Recommended improvements with priorities

**P0 – must fix before any result can be trusted**
1. Fix late-entry evaluation (3.1): only signal on a candle that closed within the last poll window(s), or evaluate strictly from the entry timestamp.
2. Backtest realism (3.4): commission, slippage, swap; train / validation / final out-of-sample split; profit factor, expectancy, avg win/loss, max consecutive losses, Wilson confidence interval on win rate.
3. Verify MT5 connection and data quality on your real broker (Stage 2), including `terminal_info().connected` (3.7) and symbol spec / minimum lot.

**P1 – signal quality**

4. Tighten the S/R and breakout definitions (3.2): level strength (touches), recency, a minimum break size, and retest logic.
5. Remove double counting (3.3): one trend vote, one momentum vote, one location (S/R) vote, one trigger (pattern) vote. Measure redundancy on real data.
6. Multi-timeframe filter (3.5): higher TF sets direction, setup TF finds the trade, lower TF confirms.
7. Structure-aware SL (3.6) and a top-level **NO TRADE** output (§9).
8. News/event no-trade windows plus spread-spike and volatility-spike detection (§7). A manually maintained calendar is acceptable if official feeds are not reachable.

**P2 – research breadth (only after P0 makes testing trustworthy)**

9. Additional candle patterns, then chart patterns and SMC-style structure (BOS/CHoCH, FVG, order blocks, sweeps), each with a per-pattern statistics table.
10. Indicator additions where they add *independent* information (ADX for regime, Bollinger/Keltner for volatility, tick-volume spikes) instead of more momentum oscillators.
11. Historical candle store in SQLite so research is repeatable and not limited to the terminal's bar limit.

**P3 – product & operations**

12. Dashboard screens: backtest, strategy performance, risk, calendar, patterns, logs.
13. Notifications: invalidation, events, spread and volatility alerts; de-noise weekend stale alerts (3.16).
14. Security: per-client lockout that works behind Tailscale, a CSP header, a token revocation option, daily DB backup, a `/health` endpoint.
15. Small fixes: 3.9, 3.11 (use ≥1,000 candles live), 3.12–3.15, 3.17, and the unused-code items in §4.
16. ML: only if Stage 7 yields enough real, out-of-sample-validated trades. Chronological splits and calibration are required.

---

## 9. Decisions needed from you

1. **Primary goal for Stage 7:** positive expectancy after costs (recommended) or win rate > 50% first?
2. **Stage 2 access:** may I start your MT5 terminal from Python (read-only: prices, symbol spec, account info), and is it logged in to a **demo** or a **live** account?
3. **Version control:** may I make a first git commit of the current code before changes start, so every later stage can be compared and undone?

---

## 10. Resolution (2026-11-30, same day)

**Change of direction from the user:** the bot must work from the iPhone without a laptop and at no cost.
The iPhone MT5 app cannot be connected to a bot, so the system now runs on **GitHub Actions** (free, every ~15 min).
It uses the **Twelve Data** XAU/USD spot feed, publishes a static **iPhone Home Screen app on GitHub Pages**, and sends **Telegram** alerts.
The password-protected FastAPI server (`goldbot/api.py`) was removed: a static app has no server to log in to, and the
published page contains no secrets. MT5 remains available as a read-only data source on Windows.

**Stage 2 facts measured on the user's MT5 (MetaQuotes-Demo, read-only):** XAUUSD contract 100 oz, min lot 0.01, step 0.01,
tick value $1 per 0.01 move per lot; `order_calc_profit` for 0.01 lot and a $5 adverse move = −$5.00; `order_calc_margin`
for 0.01 lot = $36.55 at 1:100. That is above the whole $26 balance. History: M5 since 2025-06, M15 since 2022-09,
H1 since 2009-12, H4/D1 since 2004-06; 0 OHLC errors; median spread 6–16 points.

| Finding | Status |
|---|---|
| 3.1 Late entries scored with pre-entry prices | **Fixed.** Only candles closed ≤ 20 min ago can signal; outcomes use M5 candles starting at the entry time (`engine.py`, `evaluator.py`); tested |
| 3.2 S/R point almost always true | **Fixed.** Strong levels need ≥ 2 touches; breakouts must close ≥ 0.2 ATR beyond; bounces need a ≥ 40% rejection wick; sweeps need depth. Location vote now fires on 19% of bars (was 33–36%), measured on demo data |
| 3.3 Double-counted momentum | **Fixed.** Six independent votes: trend, higher timeframe, momentum (MACD + RSI = one vote), structure *event*, location, trigger |
| 3.4 Backtest without costs / out-of-sample | **Fixed.** Spread, slippage and commission in every R; 60/20/20 chronological split; selection on validation only; final test reported once with 95% ranges; look-ahead test |
| 3.5 No multi-timeframe filter | **Fixed.** M15→H1, H1→H4 (closed HTF candles only); opposing HTF is a hard block |
| 3.6 SL ignores structure | **Fixed.** Stop beyond the nearest swing/pattern extreme, clamped to 1–3 ATR |
| 3.7 `is_connected` ignored broker link | **Fixed.** Uses `terminal_info().connected` |
| 3.8 Daily loss on hypothetical trades | Changed: daily loss, losing-streak and signal-count limits count only tradable (OK) signals |
| 3.9 Expiry on forming candle | **Fixed.** Expiry only on closed candles; tested |
| 3.10 Global login lockout | Removed with the login server (static app) |
| 3.11 Live/backtest EMA drift | **Fixed.** Live uses 1,000 candles; the backtest uses the same code |
| 3.12 RSI flat = 100 | **Fixed** (= 50); tested |
| 3.13–3.17 | Fixed: trend label; daily summary and backups stored in the DB (no double send); weekend has no data requests or alerts; errors are shown per timeframe; PNG Home Screen icons |
| Missing patterns / structure | Added: 23 candle patterns, 15 chart patterns, BOS/CHoCH, FVG, order blocks, equal highs/lows, sweeps, Fibonacci, range. Trendline breakouts are **not** implemented |
| Missing indicators | Added ADX, Bollinger width, tick-volume ratio. Stochastic/CCI/Williams %R deliberately **not** added (they duplicate RSI) |
| News engine | FOMC from federalreserve.gov (56 meetings parsed; 2026 dates verified against the page). BLS returns HTTP 403 to automated requests, so CPI/NFP go in `events.yaml`. No consensus forecasts (not freely available) |
| Notifications | New / blocked / outcome / invalidated / news / volatility / data problem / daily summary; each sent once (alerts table) |
| Security | No secrets in the frontend; CSP header; workflow inputs validated and passed through env; Telegram token never logged |
| Tests | 41 automated tests, all passing |

**Not yet done (needs the user's free Twelve Data key):** real-data backtest, strategy comparison and pattern statistics.
Until those run, **no strategy edge is claimed.**
