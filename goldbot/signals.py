"""Signal scoring: six INDEPENDENT votes per direction (max 6).

   1 Trend      setup-timeframe EMA stack: close > EMA20 > EMA50 > EMA200 (mirror for SELL)
   2 HTF        higher timeframe agrees (its close vs EMA50/EMA200). Opposing HTF = hard block.
   3 Momentum   MACD histogram > 0 and rising AND RSI 50-70 (one combined vote, they are correlated)
   4 Structure  a fresh BOS / CHoCH (last 3 candles) or a confirmed chart-pattern breakout
   5 Location   breakout / retest / bounce at a strong (>= 2-touch) level, or a liquidity sweep
   6 Trigger    a directional candlestick pattern on the signal candle

Score >= min_score -> BUY/SELL, >= watch_score -> WAIT (moderate), else WAIT.
Scores are heuristic confidence points, NOT win probabilities.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import pandas as pd

from .chartpatterns import detect_chart_patterns
from .regime import describe as describe_regime
from .patterns import detect_patterns
from .structure import analyze_structure


@dataclass
class Analysis:
    timeframe: str
    candle_time: str                 # OPEN time (UTC) of the closed candle the analysis is based on
    close: float
    action: str                      # BUY / SELL / WAIT
    grade: str                       # strong / moderate / none
    score: int
    direction: str | None            # better side even when WAIT
    bull_score: int
    bear_score: int
    bull_reasons: list[str] = field(default_factory=list)
    bear_reasons: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    trend: str = "sideways"
    htf: str | None = None
    htf_trend: str = "unknown"
    regime: str = "unknown"
    regime_info: dict = field(default_factory=dict)
    stop_anchor: float | None = None  # structural level the stop should sit beyond
    invalidation: list[str] = field(default_factory=list)
    structure: dict = field(default_factory=dict)
    indicators: dict = field(default_factory=dict)
    patterns: list[dict] = field(default_factory=list)
    chart_patterns: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _f(x, nd=4):
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) else round(x, nd)


def htf_trend(htf_closed: pd.DataFrame | None) -> str:
    """Higher-timeframe direction from its last CLOSED candle (indicators already added)."""
    if htf_closed is None or len(htf_closed) < 2:
        return "unknown"
    r = htf_closed.iloc[-1]
    if pd.isna(r.ema200):
        return "unknown"
    if r.close > r.ema50 > r.ema200:
        return "bullish"
    if r.close < r.ema50 < r.ema200:
        return "bearish"
    return "sideways"


def quality_filters(a: "Analysis", s, close_time) -> list[str]:
    """Optional filters from settings, shared by the live engine and the backtest.
    Returns the reasons a BUY/SELL setup is filtered out (empty = passes)."""
    from .db import session_of  # local import: db does not depend on signals
    d = a.direction
    if not d:
        return []
    out = []
    sess = session_of(pd.Timestamp(close_time).to_pydatetime())
    if sess not in s.sessions:
        out.append(f"Session filter: {sess} not in allowed sessions")
    adx = a.indicators.get("adx")
    if a.regime in getattr(s, "block_regimes", ()):
        out.append(f"Regime filter: {a.regime_info.get('label', a.regime)}")
    if s.min_adx and (adx is None or adx < s.min_adx):
        out.append(f"Trend too weak: ADX {adx if adx is None else round(adx)} < {s.min_adx:g}")
    atr, ema20 = a.indicators.get("atr"), a.indicators.get("ema20")
    if s.max_extension_atr and atr and ema20 is not None:
        ext = abs(a.close - ema20) / atr
        if ext > s.max_extension_atr:
            out.append(f"Price stretched {ext:.1f} ATR from EMA20 (chasing)")
    if s.require_trend_vote:
        reasons = a.bull_reasons if d == "BUY" else a.bear_reasons
        if not any(r.startswith("Trend:") for r in reasons):
            out.append("EMA trend vote missing")
    return out


def analyze(df: pd.DataFrame, timeframe: str, htf_closed: pd.DataFrame | None = None, htf_name: str | None = None,
            min_score: int = 5, watch_score: int = 4, require_htf: bool = True,
            abnormal_range_atr: float = 3.0) -> Analysis:
    """df: CLOSED candles with indicators; last row = just-closed candle."""
    last, prev = df.iloc[-1], df.iloc[-2]
    atr_v = float(last.atr)
    close = float(last.close)
    st = analyze_structure(df, atr_v, _f(last.adx))
    pats = detect_patterns(df)
    charts = [cp for cp in detect_chart_patterns(df, atr_v)]
    htf = htf_trend(htf_closed)

    votes = {"BUY": [], "SELL": []}

    # 1 Trend
    if close > last.ema20 > last.ema50 > last.ema200:
        votes["BUY"].append("Trend: price > EMA20 > EMA50 > EMA200")
    if close < last.ema20 < last.ema50 < last.ema200:
        votes["SELL"].append("Trend: price < EMA20 < EMA50 < EMA200")
    # 2 Higher timeframe
    if htf == "bullish":
        votes["BUY"].append(f"Higher timeframe ({htf_name}) bullish")
    if htf == "bearish":
        votes["SELL"].append(f"Higher timeframe ({htf_name}) bearish")
    # 3 Momentum (MACD and RSI together = one vote)
    if last.macd_hist > 0 and last.macd_hist > prev.macd_hist and 50 < last.rsi < 70:
        votes["BUY"].append(f"Momentum: MACD rising above signal, RSI {last.rsi:.0f}")
    if last.macd_hist < 0 and last.macd_hist < prev.macd_hist and 30 < last.rsi < 50:
        votes["SELL"].append(f"Momentum: MACD falling below signal, RSI {last.rsi:.0f}")
    # 4 Structure
    confirmed = [cp for cp in charts if cp.status == "confirmed"]
    for d, side in (("BUY", "bullish"), ("SELL", "bearish")):
        why = []  # needs a recent structural EVENT; the plain swing trend is already in votes 1-2
        if st.choch == side:
            why.append("change of character")
        elif st.bos == side:
            why.append("break of structure" + (" in trend" if st.trend == side else ""))
        why += [f"{cp.name} confirmed" for cp in confirmed if cp.direction == side]
        if why:
            votes[d].append("Structure: " + ", ".join(why))
    # 5 Location
    for d, side in (("BUY", "bullish"), ("SELL", "bearish")):
        why = []
        if st.breakout == side:
            why.append("breakout through strong level")
        if st.retest == side:
            why.append("retest of broken level held")
        if st.bounce == side:
            why.append(f"{'bounce at support' if side == 'bullish' else 'rejection at resistance'}"
                       f" ({st.support if side == 'bullish' else st.resistance:.2f})")
        if st.sweep == side:
            why.append("liquidity sweep reversed")
        if why:
            votes[d].append("Location: " + ", ".join(why))
    # 6 Trigger
    for d, side in (("BUY", "bullish"), ("SELL", "bearish")):
        names = [p.name for p in pats if p.direction == side]
        if names:
            votes[d].append("Trigger: " + ", ".join(names))

    bull, bear = len(votes["BUY"]), len(votes["SELL"])
    direction = "BUY" if bull > bear else "SELL" if bear > bull else None
    score = max(bull, bear)

    blockers = []
    rng = float(last.high - last.low)
    if atr_v > 0 and rng > abnormal_range_atr * atr_v:
        blockers.append(f"Abnormal volatility: last candle range {rng:.2f} > {abnormal_range_atr:g}x ATR")
    if direction and require_htf:
        if htf == "unknown":
            blockers.append(f"Higher timeframe ({htf_name}) data unavailable")
        elif (direction == "BUY" and htf == "bearish") or (direction == "SELL" and htf == "bullish"):
            blockers.append(f"Against the higher timeframe ({htf_name} {htf})")

    if direction and score >= min_score and not blockers:
        action, grade = direction, "strong"
    elif direction and score >= watch_score:
        action, grade = "WAIT", "moderate"
    else:
        action, grade = "WAIT", "none"

    # Stop anchor & invalidation for the leading direction
    anchor, invalid = None, []
    if direction == "BUY":
        lows = [p for _, p in st.swing_lows if p < close] + [p.low for p in pats if p.direction == "bullish"]
        anchor = max(lows) if lows else None  # nearest structural low below price
        if anchor:
            invalid.append(f"Close below {anchor:.2f} (structure low)")
        invalid.append(f"{htf_name or 'Higher timeframe'} trend turns bearish")
    elif direction == "SELL":
        highs = [p for _, p in st.swing_highs if p > close] + [p.high for p in pats if p.direction == "bearish"]
        anchor = min(highs) if highs else None
        if anchor:
            invalid.append(f"Close above {anchor:.2f} (structure high)")
        invalid.append(f"{htf_name or 'Higher timeframe'} trend turns bullish")
    if direction:
        invalid.append("An opposite signal appears on this timeframe")

    reg = describe_regime(df)
    ema_side = ("bullish" if close > last.ema50 > last.ema200 else
                "bearish" if close < last.ema50 < last.ema200 else "sideways")

    return Analysis(
        timeframe=timeframe, candle_time=pd.Timestamp(last.time).isoformat(), close=close,
        action=action, grade=grade, score=score, direction=direction, bull_score=bull, bear_score=bear,
        bull_reasons=votes["BUY"], bear_reasons=votes["SELL"], blockers=blockers,
        trend=ema_side if ema_side == st.trend or st.trend == "sideways" else "sideways",
        htf=htf_name, htf_trend=htf, regime=reg["key"], regime_info=reg, stop_anchor=_f(anchor, 2), invalidation=invalid,
        structure=st.summary(),
        indicators={k: _f(last.get(k)) for k in ("ema20", "ema50", "ema200", "rsi", "macd", "macd_signal",
                                                  "macd_hist", "atr", "adx", "bb_width", "vol_ratio")},
        patterns=[{"name": p.name, "direction": p.direction} for p in pats],
        chart_patterns=[cp.to_dict() for cp in charts],
    )
