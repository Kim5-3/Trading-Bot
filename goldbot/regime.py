"""Market regime: what kind of market the latest closed candle is in.

Uses only the current and earlier candles (no look-ahead). One label per candle, checked in this order:

  volatile     ATR in the top 5% of the last 250 candles, or the candle's range > 3 ATR  (fast, news-like market)
  squeeze      Bollinger Bands (20, 2) inside Keltner Channels (EMA20 +- 1.5 ATR)        (quiet, coiling)
  trend_up     ADX >= 25, +DI > -DI, price > EMA20 > EMA50                                (clear up-trend)
  trend_down   ADX >= 25, -DI > +DI, price < EMA20 < EMA50                                (clear down-trend)
  range        ADX < 20                                                                    (sideways)
  transition   anything else                                                               (mixed / changing)

Volatility level: low (ATR in the bottom 25% of the last 250 candles), normal, high (top 25%).

The label is DESCRIPTIVE. It only blocks signals for regimes listed in `block_regimes` in config.yaml, and
that list should only contain regimes the research (python -m goldbot.research regimes) found losing on
both the train and the validation period.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

LOOKBACK = 250
VOLATILE_RANK = 0.95
WIDE_BAR_ATR = 3.0
TREND_ADX = 25.0
RANGE_ADX = 20.0

LABELS = {
    "volatile": "High volatility",
    "squeeze": "Squeeze (quiet, coiling)",
    "trend_up": "Trending up",
    "trend_down": "Trending down",
    "range": "Ranging (sideways)",
    "transition": "Mixed / changing",
    "unknown": "Unknown",
}

MEANING = {
    "volatile": "Price is moving much faster than usual (often news). Stops get hit by noise and fills slip.",
    "squeeze": "Price is unusually quiet. A breakout often follows, but its direction is unknown until it happens.",
    "trend_up": "Clear up-trend: higher prices with a strong trend reading. BUY setups go with the flow.",
    "trend_down": "Clear down-trend: lower prices with a strong trend reading. SELL setups go with the flow.",
    "range": "No clear trend: price is going sideways. Breakouts often fail and reverse.",
    "transition": "Mixed signals: the trend is weakening or a new one is starting.",
    "unknown": "Not enough candles to judge.",
}


def add_regime(ind: pd.DataFrame) -> pd.DataFrame:
    """Adds regime, vol_level, atr_rank columns. ind must have indicator columns (add_indicators)."""
    out = ind.copy()
    atr = out["atr"]
    rank = atr.rolling(LOOKBACK, min_periods=50).rank(pct=True)
    rng = out["high"] - out["low"]
    squeeze = (out["bb_upper"] < out["ema20"] + 1.5 * atr) & (out["bb_lower"] > out["ema20"] - 1.5 * atr)
    adx = out["adx"]
    up = (adx >= TREND_ADX) & (out["plus_di"] > out["minus_di"]) & (out["close"] > out["ema20"]) & (out["ema20"] > out["ema50"])
    down = (adx >= TREND_ADX) & (out["minus_di"] > out["plus_di"]) & (out["close"] < out["ema20"]) & (out["ema20"] < out["ema50"])
    volatile = (rank >= VOLATILE_RANK) | (rng > WIDE_BAR_ATR * atr.shift(1))
    label = pd.Series("transition", index=out.index, dtype=object)
    label[adx < RANGE_ADX] = "range"
    label[down] = "trend_down"
    label[up] = "trend_up"
    label[squeeze] = "squeeze"
    label[volatile] = "volatile"
    label[adx.isna() | rank.isna()] = "unknown"
    out["regime"] = label
    out["atr_rank"] = rank
    out["vol_level"] = pd.Series("normal", index=out.index, dtype=object).mask(rank <= 0.25, "low").mask(rank >= 0.75, "high")
    out.loc[rank.isna(), "vol_level"] = "unknown"
    return out


def _last(ind: pd.DataFrame) -> tuple[str, float | None, str]:
    """Same rules as add_regime, for the last row only (fast path for the live run and the backtest)."""
    w = ind["atr"].iloc[-LOOKBACK:].to_numpy(dtype=float)
    w = w[~np.isnan(w)]
    r = ind.iloc[-1]
    if len(w) < 50 or pd.isna(r["atr"]):
        return "unknown", None, "unknown"
    v = float(r["atr"])
    rank = (np.sum(w < v) + (np.sum(w == v) + 1) / 2) / len(w)       # pandas rank(pct=True), ties = average
    vol = "low" if rank <= 0.25 else "high" if rank >= 0.75 else "normal"
    adx = r["adx"]
    if pd.isna(adx):
        return "unknown", rank, vol
    prev_atr = ind["atr"].iloc[-2] if len(ind) > 1 else np.nan
    if rank >= VOLATILE_RANK or (r["high"] - r["low"]) > WIDE_BAR_ATR * prev_atr:
        return "volatile", rank, vol
    atr = r["atr"]
    if r["bb_upper"] < r["ema20"] + 1.5 * atr and r["bb_lower"] > r["ema20"] - 1.5 * atr:
        return "squeeze", rank, vol
    if adx >= TREND_ADX and r["plus_di"] > r["minus_di"] and r["close"] > r["ema20"] > r["ema50"]:
        return "trend_up", rank, vol
    if adx >= TREND_ADX and r["minus_di"] > r["plus_di"] and r["close"] < r["ema20"] < r["ema50"]:
        return "trend_down", rank, vol
    return ("range" if adx < RANGE_ADX else "transition"), rank, vol


def describe(ind: pd.DataFrame) -> dict:
    """Regime of the LAST row, with plain-language meaning."""
    key, rank, vol = _last(ind)
    adx = ind["adx"].iloc[-1]
    return {"key": key, "label": LABELS[key], "meaning": MEANING[key], "volatility": vol,
            "atr_rank_pct": None if rank is None else round(100 * rank),
            "adx": None if pd.isna(adx) else round(float(adx), 1)}


def aligned(regime: str, direction: str | None) -> str:
    """'with' if the trade goes with a trending regime, 'against' if against it, else 'neutral'."""
    if regime == "trend_up":
        return "with" if direction == "BUY" else "against" if direction == "SELL" else "neutral"
    if regime == "trend_down":
        return "with" if direction == "SELL" else "against" if direction == "BUY" else "neutral"
    return "neutral"
