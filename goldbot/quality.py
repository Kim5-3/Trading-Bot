"""Data-quality checks on cleaned candles, run every live cycle (report and warn; no silent fixes).

Cleaning (datasource.clean_candles) already removes duplicates, out-of-order rows, weekend bars and
impossible OHLC. This module reports what cleaning cannot fix:

- missing candles: candle slots inside trading hours (market_state == "open") with no candle,
  counted over the recent window. Weekend and the daily 17:00-18:00 New York break are expected gaps.
- price jumps: |open - previous close| in ATR units between two candles that should be continuous
  (no closure in between). A large jump usually means a data glitch or a news spike.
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
        return {"candles": 0, "warnings": [f"{timeframe}: no candles"]}
    step = pd.Timedelta(minutes=TIMEFRAME_MINUTES[timeframe])
    w = df.tail(WINDOW + 1).reset_index(drop=True)
    times = pd.to_datetime(w["time"], utc=True)
    tr = pd.concat([w["high"] - w["low"], (w["high"] - w["close"].shift()).abs(),
                    (w["low"] - w["close"].shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14, min_periods=5).mean()
    missing, jumps = 0, []
    for i in range(1, len(w)):
        t0, t1 = times.iloc[i - 1], times.iloc[i]
        if t1 - t0 > step:
            missing += _expected_slots(t0, t1, step)
        if _continuous(t0, t1, step) and pd.notna(atr.iloc[i - 1]) and atr.iloc[i - 1] > 0:
            size = abs(w["open"].iloc[i] - w["close"].iloc[i - 1]) / atr.iloc[i - 1]
            if size > JUMP_ATR:
                jumps.append({"time": t1.isoformat(), "atr": round(float(size), 1)})
    warnings = []
    if missing > MAX_MISSING:
        warnings.append(f"{timeframe}: {missing} candles missing in trading hours (last {WINDOW})")
    recent = times.iloc[max(0, len(w) - RECENT_JUMP_BARS)]
    if any(pd.Timestamp(j["time"]) >= recent for j in jumps):
        warnings.append(f"{timeframe}: price jumped more than {JUMP_ATR:g} ATR between recent candles - check the chart")
    return {"candles": int(len(df)), "latest": times.iloc[-1].isoformat(),
            "age_minutes": round((pd.Timestamp(now) - times.iloc[-1]).total_seconds() / 60 - step.total_seconds() / 60, 1),
            "missing_recent": int(missing), "jumps": jumps[-5:], "warnings": warnings}
