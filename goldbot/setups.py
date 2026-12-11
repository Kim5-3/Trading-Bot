"""Independent strategy setups, each one precise rule, tested ONE AT A TIME by `research strategies`.

Every setup sees only CLOSED candles: the analysis of the just-closed candle (signals.Analysis, whose
swings need k bars on the right and so never use future data) and context columns built from past bars
only (add_context). A setup returns (direction, stop_anchor) or None. The stop anchor is the price the
stop should sit beyond; risk.plan_trade keeps the stop between sl_min_atr and sl_max_atr.

Gold-specific context:
  pdh / pdl     previous trading day's high / low (trading day starts 17:00 New York time)
  asia_hi / lo  00:00-07:00 UTC range of the current UTC day, available once that range has closed
  squeeze       Bollinger Bands (20, 2) inside Keltner Channels (EMA20 +- 1.5 ATR) = volatility contraction
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import TIMEFRAME_MINUTES


def add_context(ind: pd.DataFrame, tf: str) -> pd.DataFrame:
    out = ind.copy()
    if TIMEFRAME_MINUTES[tf] > 60:
        raise ValueError("setups are defined for M5..H1")
    t = pd.to_datetime(out["time"], utc=True)
    # previous trading day (New York 17:00 roll)
    day = (t.dt.tz_convert("America/New_York") + pd.Timedelta(hours=7)).dt.date
    daily = out.groupby(day).agg(dh=("high", "max"), dl=("low", "min"))
    prev = daily.shift(1)
    out["pdh"] = day.map(prev["dh"]).astype(float)
    out["pdl"] = day.map(prev["dl"]).astype(float)
    # Asian range of the current UTC day, usable only after it closed (07:00 UTC)
    utc_day = t.dt.date
    asia_mask = t.dt.hour < 7          # bars opening 00:00-06:59 UTC (all closed by 07:00 for M5..H1)
    asia = out[asia_mask].groupby(utc_day[asia_mask]).agg(ah=("high", "max"), al=("low", "min"))
    after = t.dt.hour >= 7
    out["asia_hi"] = np.where(after, utc_day.map(asia["ah"]).astype(float), np.nan)
    out["asia_lo"] = np.where(after, utc_day.map(asia["al"]).astype(float), np.nan)
    # volatility squeeze
    kc_up, kc_lo = out["ema20"] + 1.5 * out["atr"], out["ema20"] - 1.5 * out["atr"]
    sq = (out["bb_upper"] < kc_up) & (out["bb_lower"] > kc_lo)
    out["squeeze"] = sq
    out["squeeze_released"] = (~sq) & sq.shift(1, fill_value=False).rolling(6, min_periods=1).max().astype(bool)
    for c in ("open", "high", "low", "close", "ema20", "macd_hist"):
        out[f"prev_{c}"] = out[c].shift(1)
    out["utc_hour"] = t.dt.hour
    return out


def _side(d: str) -> str:
    return "bullish" if d == "BUY" else "bearish"


def _bull_body(r) -> bool:
    return r["close"] > r["open"]


def _bear_body(r) -> bool:
    return r["close"] < r["open"]


# ---------------------------------------------------------------------------- setups
def ema_pullback(a, r):
    """Trend pullback: EMA20 > EMA50 > EMA200, the previous candle dipped to EMA20 (within 0.1 ATR),
    this candle closes back above EMA20 with a bullish body. Mirror for SELL. Stop below the dip."""
    atr = r["atr"]
    if r["ema20"] > r["ema50"] > r["ema200"] and r["prev_low"] <= r["prev_ema20"] + 0.1 * atr \
            and r["close"] > r["ema20"] and _bull_body(r):
        return "BUY", min(r["low"], r["prev_low"])
    if r["ema20"] < r["ema50"] < r["ema200"] and r["prev_high"] >= r["prev_ema20"] - 0.1 * atr \
            and r["close"] < r["ema20"] and _bear_body(r):
        return "SELL", max(r["high"], r["prev_high"])
    return None


def breakout_retest(a, r):
    """A strong (>= 2 touch) level was broken recently and this candle retested it and held."""
    s = a.structure.get("retest")
    return ("BUY", a.stop_anchor) if s == "bullish" else ("SELL", a.stop_anchor) if s == "bearish" else None


def sweep_reversal(a, r):
    """Liquidity sweep: wick beyond the last swing low/high by >= 0.1 ATR, close back inside, wick >= 50%."""
    s = a.structure.get("sweep")
    return ("BUY", r["low"]) if s == "bullish" else ("SELL", r["high"]) if s == "bearish" else None


def bos_continuation(a, r):
    """Fresh break of structure in the direction of the swing trend (not a change of character)."""
    st = a.structure
    if st.get("bos") and not st.get("choch") and st.get("bos") == st.get("trend"):
        return ("BUY" if st["bos"] == "bullish" else "SELL"), a.stop_anchor
    return None


def choch_reversal(a, r):
    """Change of character: first break against the prior swing trend."""
    c = a.structure.get("choch")
    return ("BUY", a.stop_anchor) if c == "bullish" else ("SELL", a.stop_anchor) if c == "bearish" else None


def fvg_retrace(a, r):
    """Price trades back into the newest unfilled fair value gap in the EMA50/200 trend direction and
    closes back out of it on the trend side."""
    for g in a.structure.get("fvg") or []:
        if g["type"] == "bullish" and r["ema50"] > r["ema200"] and r["low"] <= g["top"] and r["close"] > g["top"]:
            return "BUY", min(r["low"], g["bottom"])
        if g["type"] == "bearish" and r["ema50"] < r["ema200"] and r["high"] >= g["bottom"] and r["close"] < g["bottom"]:
            return "SELL", max(r["high"], g["top"])
        break  # newest gap only
    return None


def order_block_rejection(a, r):
    """Price returns to the order block behind the latest break of structure and rejects it."""
    ob = a.structure.get("order_block")
    if not ob:
        return None
    if ob["type"] == "bullish" and r["low"] <= ob["high"] and r["close"] > ob["high"] and _bull_body(r):
        return "BUY", min(r["low"], ob["low"])
    if ob["type"] == "bearish" and r["high"] >= ob["low"] and r["close"] < ob["low"] and _bear_body(r):
        return "SELL", max(r["high"], ob["high"])
    return None


def sr_bounce(a, r):
    """Rejection wick (>= 40%) at a strong support / resistance level."""
    b = a.structure.get("bounce")
    return ("BUY", r["low"]) if b == "bullish" else ("SELL", r["high"]) if b == "bearish" else None


def pattern_at_level(a, r):
    """A directional candlestick pattern at a strong level (bounce) or after a sweep: pattern WITH location."""
    st = a.structure
    for d in ("BUY", "SELL"):
        side = _side(d)
        if any(p["direction"] == side for p in a.patterns) and (st.get("bounce") == side or st.get("sweep") == side):
            return d, (r["low"] if d == "BUY" else r["high"])
    return None


def momentum_continuation(a, r):
    """Strong trend (ADX >= 25, DI aligned), MACD histogram growing, RSI 55-70 (30-45 for SELL), close beyond
    EMA20 and beyond the previous close."""
    if r["adx"] >= 25:
        if r["plus_di"] > r["minus_di"] and r["macd_hist"] > 0 and 55 <= r["rsi"] <= 70 and r["close"] > r["ema20"] \
                and r["macd_hist"] > r["prev_macd_hist"] and r["close"] > r["prev_close"]:
            return "BUY", a.stop_anchor
        if r["minus_di"] > r["plus_di"] and r["macd_hist"] < 0 and 30 <= r["rsi"] <= 45 and r["close"] < r["ema20"] \
                and r["macd_hist"] < r["prev_macd_hist"] and r["close"] < r["prev_close"]:
            return "SELL", a.stop_anchor
    return None


def squeeze_breakout(a, r):
    """Volatility contraction (BB inside Keltner) just released, candle closes outside the Bollinger Band."""
    if not r["squeeze_released"]:
        return None
    if r["close"] > r["bb_upper"] and _bull_body(r):
        return "BUY", r["ema20"]
    if r["close"] < r["bb_lower"] and _bear_body(r):
        return "SELL", r["ema20"]
    return None


def range_fade(a, r):
    """Range market (ADX < 18, 50-bar band < 8 ATR): fade the band edge with a rejection candle."""
    st = a.structure
    if not st.get("in_range"):
        return None
    lo, hi, atr = st["range_low"], st["range_high"], r["atr"]
    if r["low"] <= lo + 0.3 * atr and r["close"] > lo and _bull_body(r):
        return "BUY", r["low"]
    if r["high"] >= hi - 0.3 * atr and r["close"] < hi and _bear_body(r):
        return "SELL", r["high"]
    return None


def pdh_pdl_sweep(a, r):
    """Previous-day high/low liquidity grab: wick through it by >= 0.1 ATR, close back inside."""
    atr = r["atr"]
    if np.isnan(r["pdl"]):
        return None
    if r["low"] < r["pdl"] - 0.1 * atr and r["close"] > r["pdl"]:
        return "BUY", r["low"]
    if r["high"] > r["pdh"] + 0.1 * atr and r["close"] < r["pdh"]:
        return "SELL", r["high"]
    return None


def asian_range_breakout(a, r):
    """London session (07:00-12:00 UTC): first close beyond the Asian range."""
    if np.isnan(r["asia_hi"]) or not 7 <= r["utc_hour"] < 12:
        return None
    if r["close"] > r["asia_hi"] and r["prev_close"] <= r["asia_hi"]:
        return "BUY", r["asia_lo"] if r["asia_hi"] - r["asia_lo"] < 3 * r["atr"] else r["ema20"]
    if r["close"] < r["asia_lo"] and r["prev_close"] >= r["asia_lo"]:
        return "SELL", r["asia_hi"] if r["asia_hi"] - r["asia_lo"] < 3 * r["atr"] else r["ema20"]
    return None


CANDIDATE_MAX_EXTENSION_ATR = 1.5   # research 11 Dec 2026 (docs/research/2026-12-11-h1-buy-vs-sell.md)


def no_chasing_buy(a) -> bool:
    """The live six-vote BUY (score >= 5) while price is still within 1.5 ATR of EMA20."""
    atr, ema20 = a.indicators.get("atr"), a.indicators.get("ema20")
    if a.direction != "BUY" or a.bull_score < 5 or not atr or ema20 is None:
        return False
    return abs(a.close - ema20) / atr <= CANDIDATE_MAX_EXTENSION_ATR


def six_vote_buy_no_chasing(a, r):
    """Research candidate: six-vote BUY at score >= 5, only within 1.5 ATR of EMA20 (no SELLs)."""
    if no_chasing_buy(a):
        return "BUY", a.stop_anchor
    return None


SETUPS = {
    "EMA trend pullback": ema_pullback,
    "Breakout and retest": breakout_retest,
    "Liquidity sweep reversal": sweep_reversal,
    "BOS continuation": bos_continuation,
    "CHoCH reversal": choch_reversal,
    "FVG retracement": fvg_retrace,
    "Order block rejection": order_block_rejection,
    "Support/resistance bounce": sr_bounce,
    "Candle pattern at level": pattern_at_level,
    "Momentum continuation": momentum_continuation,
    "Volatility squeeze breakout": squeeze_breakout,
    "Range fade": range_fade,
    "Previous-day high/low sweep": pdh_pdl_sweep,
    "Asian range breakout (London)": asian_range_breakout,
    "Six-vote BUY (no chasing)": six_vote_buy_no_chasing,
}
