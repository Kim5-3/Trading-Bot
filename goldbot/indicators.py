"""Technical indicators (custom pandas implementations; Wilder smoothing where standard).

Chosen to give *independent* information, not many copies of the same signal:
  trend      EMA 20/50/200, ADX(14) (+DI/-DI) for trend strength / regime
  momentum   RSI(14), MACD(12,26,9)            (Stochastic/CCI/Williams %R would duplicate RSI)
  volatility ATR(14), Bollinger(20,2) bandwidth
  volume     tick-volume 20-bar average and spike ratio (when the feed provides volume)
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False, min_periods=period).mean()


def wilder(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    avg_gain = wilder(delta.clip(lower=0), period)
    avg_loss = wilder(-delta.clip(upper=0), period)
    out = 100 - 100 / (1 + avg_gain / avg_loss)
    out[(avg_loss == 0) & (avg_gain > 0)] = 100.0
    out[(avg_loss == 0) & (avg_gain == 0)] = 50.0  # perfectly flat: neutral, not 100
    return out


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return line, sig, line - sig


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift()
    return pd.concat([df["high"] - df["low"], (df["high"] - prev_close).abs(),
                      (df["low"] - prev_close).abs()], axis=1).max(axis=1)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    return wilder(true_range(df), period)


def adx(df: pd.DataFrame, period: int = 14):
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    tr = wilder(true_range(df), period)
    plus_di = 100 * wilder(plus_dm, period) / tr
    minus_di = 100 * wilder(minus_dm, period) / tr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return wilder(dx, period), plus_di, minus_di


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    c = out["close"]
    out["ema20"], out["ema50"], out["ema200"] = ema(c, 20), ema(c, 50), ema(c, 200)
    out["rsi"] = rsi(c, 14)
    out["macd"], out["macd_signal"], out["macd_hist"] = macd(c)
    out["atr"] = atr(out, 14)
    out["adx"], out["plus_di"], out["minus_di"] = adx(out, 14)
    mid = c.rolling(20).mean()
    sd = c.rolling(20).std(ddof=0)
    out["bb_upper"], out["bb_lower"] = mid + 2 * sd, mid - 2 * sd
    out["bb_width"] = (4 * sd) / mid * 100
    vol = out["volume"] if "volume" in out else pd.Series(0.0, index=out.index)
    out["vol_ma"] = vol.rolling(20).mean()
    out["vol_ratio"] = (vol / out["vol_ma"]).where(out["vol_ma"] > 0)
    return out


def regime(row) -> str:
    """'trending' / 'ranging' / 'transition' from ADX."""
    a = row.get("adx") if hasattr(row, "get") else row["adx"]
    if a is None or pd.isna(a):
        return "unknown"
    return "trending" if a >= 25 else "ranging" if a < 18 else "transition"


MIN_BARS = 250  # warm-up before signals; live fetches 1000 candles so EMA200 is settled
