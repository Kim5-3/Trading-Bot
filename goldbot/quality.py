"""Data-quality checks on cleaned candles, run every live cycle (report and warn; no silent fixes).

Cleaning (datasource.clean_candles) already removes duplicates, out-of-order rows, weekend bars and
impossible OHLC. This module reports what cleaning cannot fix:

- missing candles: candle slots inside trading hours (market_state == "open") with no candle,
  counted over the recent window. Weekend and the daily 17:00-18:00 New York break are expected gaps.
- price jumps: |open - previous close| in ATR units between two candles that should be continuous
  (no closure in between). A large jump usually means a data glitch or a news spike.
- frozen price: the last few closed candles have no range and the same close. In 115,000 real M5
  candles (Twelve Data, 2025-26) this never happened even 3 times in a row, so it means a stuck feed.
- reopening gap (a note, not a data error): the market reopened more than 1 ATR away from the last
  close (about 4% of reopenings in 2023-26 H1 data). The first candles after a gap are often erratic.
- timeframes disagree (cross_check): a higher-timeframe candle must equal its lower-timeframe candles
  added up (open, high, low, close). In 9,451 real hours and 2,291 real 4-hour candles the feed matched
  exactly, so a difference means one of the two downloads is wrong.
- quote vs candles (quote_check): the live Bid must be near the last closed candle's close.
- candles from the future: a candle time after the run time means a clock or time-zone problem.
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd

from .config import TIMEFRAME_MINUTES
from .markethours import market_state

WINDOW = 100            # recent candles checked
MAX_MISSING = 2         # more missing candles than this in the window -> warning
JUMP_ATR = 3.0          # open-vs-previous-close jump above this many ATR -> flagged
RECENT_JUMP_BARS = 3    # a flagged jump within the last few candles -> warning
FROZEN_BARS = 3         # this many flat, unchanged closed candles in a row -> warning
GAP_ATR = 1.0           # reopening this many ATR from the last close -> note
CROSS_CANDLES = 6       # recent higher-timeframe candles compared with their lower-timeframe candles
CROSS_MIN_USD = 0.5     # differences below this (or CROSS_ATR x ATR) are ignored
CROSS_ATR = 0.25
QUOTE_MAX_PCT = 0.5     # live Bid this far (%) from the last closed candle close -> warning


def _expected_slots(t0: pd.Timestamp, t1: pd.Timestamp, step: pd.Timedelta) -> int:
    """Candle start times strictly between t0 and t1 that fall in open market hours."""
    n, t = 0, t0 + step
    while t < t1:
        if market_state(t.to_pydatetime()) == "open":
            n += 1
        t += step
    return n


def _continuous(t0: pd.Timestamp, t1: pd.Timestamp, step: pd.Timedelta) -> bool:
    """True when no closure lies between two consecutive candles (so their prices should join up)."""
    return t1 - t0 == step and market_state(t1.to_pydatetime()) == "open"


def check(df: pd.DataFrame, timeframe: str, now: datetime) -> dict:
    """Quality report for one timeframe. df: cleaned candles with time/open/high/low/close."""
    if df is None or df.empty:
        return {"candles": 0, "warnings": [f"{timeframe}: no candles"], "notes": []}
    step = pd.Timedelta(minutes=TIMEFRAME_MINUTES[timeframe])
    w = df.tail(WINDOW + 1).reset_index(drop=True)
    times = pd.to_datetime(w["time"], utc=True)
    tr = pd.concat([w["high"] - w["low"], (w["high"] - w["close"].shift()).abs(),
                    (w["low"] - w["close"].shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14, min_periods=5).mean()
    missing, jumps, gap = 0, [], None
    for i in range(1, len(w)):
        t0, t1 = times.iloc[i - 1], times.iloc[i]
        if t1 - t0 > step:
            missing += _expected_slots(t0, t1, step)
        if pd.isna(atr.iloc[i - 1]) or atr.iloc[i - 1] <= 0:
            continue
        move = float(w["open"].iloc[i] - w["close"].iloc[i - 1])
        size = abs(move) / atr.iloc[i - 1]
        if _continuous(t0, t1, step):
            if size > JUMP_ATR:
                jumps.append({"time": t1.isoformat(), "atr": round(float(size), 1)})
        elif t1 - t0 > step and i >= len(w) - RECENT_JUMP_BARS and size > GAP_ATR:
            gap = {"time": t1.isoformat(), "usd": round(move, 2), "atr": round(float(size), 1)}
    warnings, notes = [], []
    if times.iloc[-1] > pd.Timestamp(now):
        warnings.append(f"{timeframe}: candle time {times.iloc[-1]:%H:%M} UTC is in the future - clock or time-zone problem")
    closed = w[times + step <= pd.Timestamp(now)].tail(FROZEN_BARS)
    if len(closed) == FROZEN_BARS and (closed["high"] == closed["low"]).all() and closed["close"].nunique() == 1 \
            and all(market_state(t.to_pydatetime()) == "open" for t in pd.to_datetime(closed["time"], utc=True)):
        warnings.append(f"{timeframe}: price has not moved for {FROZEN_BARS} candles - the price feed may be stuck")
    if gap:
        notes.append(f"{timeframe}: market reopened {abs(gap['usd']):.2f} {'above' if gap['usd'] > 0 else 'below'} "
                     f"the last close ({gap['atr']:g} ATR) - the first candles after a gap are often erratic")
    if missing > MAX_MISSING:
        warnings.append(f"{timeframe}: {missing} candles missing in trading hours (last {WINDOW})")
    recent = times.iloc[max(0, len(w) - RECENT_JUMP_BARS)]
    if any(pd.Timestamp(j["time"]) >= recent for j in jumps):
        warnings.append(f"{timeframe}: price jumped more than {JUMP_ATR:g} ATR between recent candles - check the chart")
    return {"candles": int(len(df)), "latest": times.iloc[-1].isoformat(),
            "age_minutes": round((pd.Timestamp(now) - times.iloc[-1]).total_seconds() / 60 - step.total_seconds() / 60, 1),
            "missing_recent": int(missing), "jumps": jumps[-5:], "gap": gap, "warnings": warnings, "notes": notes}


def cross_check(lower: pd.DataFrame, lower_tf: str, higher: pd.DataFrame, higher_tf: str, now: datetime) -> list[str]:
    """Recent closed higher-timeframe candles vs the lower-timeframe candles inside them.
    Only candles whose lower-timeframe candles are all present are compared."""
    if lower is None or higher is None or lower.empty or higher.empty:
        return []
    lstep = pd.Timedelta(minutes=TIMEFRAME_MINUTES[lower_tf])
    hstep = pd.Timedelta(minutes=TIMEFRAME_MINUTES[higher_tf])
    need = int(hstep / lstep)
    lo = lower.assign(t=pd.to_datetime(lower["time"], utc=True))
    hi = higher.assign(t=pd.to_datetime(higher["time"], utc=True))
    hi = hi[hi["t"] + hstep <= pd.Timestamp(now)]
    atr = float((hi["high"] - hi["low"]).tail(14).mean()) if len(hi) else 0.0
    tol = max(CROSS_MIN_USD, CROSS_ATR * atr)
    worst = None
    for _, h in hi.tail(CROSS_CANDLES).iterrows():
        sub = lo[(lo["t"] >= h["t"]) & (lo["t"] < h["t"] + hstep)]
        if len(sub) != need:
            continue
        diff = max(abs(sub["open"].iloc[0] - h["open"]), abs(sub["high"].max() - h["high"]),
                   abs(sub["low"].min() - h["low"]), abs(sub["close"].iloc[-1] - h["close"]))
        if diff > tol and (worst is None or diff > worst[1]):
            worst = (h["t"], float(diff))
    if worst is None:
        return []
    return [f"{higher_tf} candle {worst[0]:%d %b %H:%M} UTC differs by {worst[1]:.2f} from its {lower_tf} candles - "
            f"one download is wrong"]


def quote_check(bid: float, lower: pd.DataFrame, tf: str, now: datetime) -> list[str]:
    """The live Bid against the last closed candle's close."""
    if lower is None or lower.empty or not bid:
        return []
    step = pd.Timedelta(minutes=TIMEFRAME_MINUTES[tf])
    closed = lower[pd.to_datetime(lower["time"], utc=True) + step <= pd.Timestamp(now)]
    if closed.empty:
        return []
    last = float(closed["close"].iloc[-1])
    pct = abs(bid - last) / last * 100
    if pct <= QUOTE_MAX_PCT:
        return []
    return [f"Live price {bid:.2f} is {pct:.1f}% away from the last {tf} candle close {last:.2f} - one of them is wrong"]
