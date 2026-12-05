"""Candlestick pattern recognition on the most recent CLOSED candle(s).

Each pattern has explicit rules (see PATTERN_RULES). Reversal patterns require the prior-move
context (a hammer is only a hammer after a decline). A pattern is *invalidated* if price later
closes beyond the pattern's extreme (low for bullish, high for bullish->bearish mirror); that
level is returned so the signal engine can use it for stops and invalidation.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class Pattern:
    name: str
    direction: str  # bullish / bearish / neutral
    bars: int       # candles in the pattern
    low: float      # lowest low of the pattern candles
    high: float     # highest high of the pattern candles


PATTERN_RULES = {
    "Bullish engulfing": "bearish candle (body >= 0.2 ATR), then a bullish body >= 0.5 ATR and >= 1.3x larger that covers it",
    "Bearish engulfing": "mirror of bullish engulfing",
    "Hammer": "after a decline: body <= 35% of range, lower wick >= 2x body, small upper wick",
    "Hanging man": "hammer shape after an advance (bearish)",
    "Inverted hammer": "after a decline: upper wick >= 2x body, small lower wick (bullish)",
    "Shooting star": "inverted-hammer shape after an advance (bearish)",
    "Morning star": "after a decline: long bearish, small-bodied middle, bullish close above first candle's midpoint",
    "Evening star": "mirror of morning star after an advance",
    "Three white soldiers": "three long bullish candles, rising closes, each opening inside the prior body, small upper wicks",
    "Three black crows": "mirror of three white soldiers",
    "Piercing line": "after a decline: long bearish, then bullish opening <= its close and closing above its midpoint but below its open",
    "Dark cloud cover": "mirror of piercing line after an advance",
    "Bullish harami": "after a decline: long bearish, then a body inside it of <= 60% size",
    "Bearish harami": "mirror after an advance",
    "Tweezer bottom": "after a decline: bearish then bullish candle with lows within 10% of ATR",
    "Tweezer top": "mirror after an advance",
    "Dragonfly doji": "after a decline: doji with lower wick >= 60% of range and almost no upper wick",
    "Gravestone doji": "after an advance: doji with upper wick >= 60% of range and almost no lower wick",
    "Bullish pin bar": "lower wick >= 2/3 of range, body <= 1/3, range >= 0.8 ATR (any context)",
    "Bearish pin bar": "upper wick >= 2/3 of range, body <= 1/3, range >= 0.8 ATR (any context)",
    "Doji": "body <= 10% of range (indecision)",
    "Spinning top": "body 10-30% of range with both wicks larger than the body (indecision)",
    "Inside bar": "high below and low above the previous candle (compression)",
    "Outside bar": "high above and low below the previous candle (expansion)",
}


class _C:
    __slots__ = ("o", "h", "l", "c", "body", "rng", "up", "lo", "mid")

    def __init__(self, row):
        self.o, self.h, self.l, self.c = float(row.open), float(row.high), float(row.low), float(row.close)
        self.body = abs(self.c - self.o)
        self.rng = self.h - self.l
        self.up = self.h - max(self.o, self.c)
        self.lo = min(self.o, self.c) - self.l
        self.mid = (self.o + self.c) / 2

    @property
    def bull(self):
        return self.c > self.o

    @property
    def bear(self):
        return self.c < self.o


def _prior(df: pd.DataFrame, bars: int, lookback: int = 5) -> str:
    """Direction of the move into a pattern of `bars` candles."""
    if len(df) < bars + lookback + 1:
        return "flat"
    end = float(df["close"].iloc[-bars - 1])
    start = float(df["close"].iloc[-bars - 1 - lookback])
    atr_v = float(df["atr"].iloc[-1]) if "atr" in df and pd.notna(df["atr"].iloc[-1]) else abs(end - start) or 1.0
    if end < start - 0.5 * atr_v:
        return "down"
    if end > start + 0.5 * atr_v:
        return "up"
    return "flat"


def detect_patterns(df: pd.DataFrame) -> list[Pattern]:
    """Patterns completed by the last row of df (which must be a closed candle)."""
    if len(df) < 12:
        return []
    c3, c2, c1 = (_C(df.iloc[i]) for i in (-3, -2, -1))  # c1 = newest
    if c1.rng <= 0:
        return []
    avg_body = float((df["close"] - df["open"]).abs().iloc[-11:-1].mean()) or c1.rng
    atr_v = float(df["atr"].iloc[-1]) if "atr" in df and pd.notna(df["atr"].iloc[-1]) else c1.rng
    p1, p2, p3 = _prior(df, 1), _prior(df, 2), _prior(df, 3)
    out: list[Pattern] = []

    def add(name, direction, bars):
        rows = [c1, c2, c3][:bars]
        out.append(Pattern(name, direction, bars, min(r.l for r in rows), max(r.h for r in rows)))

    long2 = c2.body >= avg_body
    long3 = c3.body >= avg_body

    # --- two-candle reversals (gold rarely gaps, so engulfing also needs real size: >= 0.5 ATR body,
    #     engulfed candle >= 0.2 ATR, and at least 1.3x its body)
    sized = c1.body >= 0.5 * atr_v and c2.body >= 0.2 * atr_v and c1.body >= 1.3 * c2.body
    if sized and c2.bear and c1.bull and c1.o <= c2.c and c1.c >= c2.o:
        add("Bullish engulfing", "bullish", 2)
    if sized and c2.bull and c1.bear and c1.o >= c2.c and c1.c <= c2.o:
        add("Bearish engulfing", "bearish", 2)
    if p2 == "down" and c2.bear and long2 and c1.bull and c1.o <= c2.c and c2.mid < c1.c < c2.o:
        add("Piercing line", "bullish", 2)
    if p2 == "up" and c2.bull and long2 and c1.bear and c1.o >= c2.c and c2.o < c1.c < c2.mid:
        add("Dark cloud cover", "bearish", 2)
    inside_body = max(c1.o, c1.c) <= max(c2.o, c2.c) and min(c1.o, c1.c) >= min(c2.o, c2.c)
    if p2 == "down" and c2.bear and long2 and inside_body and c1.body <= 0.6 * c2.body:
        add("Bullish harami", "bullish", 2)
    if p2 == "up" and c2.bull and long2 and inside_body and c1.body <= 0.6 * c2.body:
        add("Bearish harami", "bearish", 2)
    if p2 == "down" and c2.bear and c1.bull and abs(c1.l - c2.l) <= 0.1 * atr_v:
        add("Tweezer bottom", "bullish", 2)
    if p2 == "up" and c2.bull and c1.bear and abs(c1.h - c2.h) <= 0.1 * atr_v:
        add("Tweezer top", "bearish", 2)

    # --- three-candle
    small_mid = c2.body <= 0.3 * c3.body
    if p3 == "down" and c3.bear and long3 and small_mid and c1.bull and c1.c > c3.mid:
        add("Morning star", "bullish", 3)
    if p3 == "up" and c3.bull and long3 and small_mid and c1.bear and c1.c < c3.mid:
        add("Evening star", "bearish", 3)
    trio = (c3, c2, c1)
    if (all(x.bull and x.body >= 0.6 * avg_body and x.up <= 0.35 * x.rng for x in trio)
            and c3.c < c2.c < c1.c and c3.o <= c2.o <= c3.c and c2.o <= c1.o <= c2.c):
        add("Three white soldiers", "bullish", 3)
    if (all(x.bear and x.body >= 0.6 * avg_body and x.lo <= 0.35 * x.rng for x in trio)
            and c3.c > c2.c > c1.c and c3.c <= c2.o <= c3.o and c2.c <= c1.o <= c2.o):
        add("Three black crows", "bearish", 3)

    # --- single-candle
    b, r = c1.body, c1.rng
    hammer_shape = 0.05 * r < b <= 0.35 * r and c1.lo >= 2 * b and c1.up <= max(0.5 * b, 0.1 * r)
    inv_shape = 0.05 * r < b <= 0.35 * r and c1.up >= 2 * b and c1.lo <= max(0.5 * b, 0.1 * r)
    if hammer_shape and p1 == "down":
        add("Hammer", "bullish", 1)
    if hammer_shape and p1 == "up":
        add("Hanging man", "bearish", 1)
    if inv_shape and p1 == "down":
        add("Inverted hammer", "bullish", 1)
    if inv_shape and p1 == "up":
        add("Shooting star", "bearish", 1)
    doji = b <= 0.1 * r
    if doji and c1.lo >= 0.6 * r and c1.up <= 0.1 * r and p1 == "down":
        add("Dragonfly doji", "bullish", 1)
    elif doji and c1.up >= 0.6 * r and c1.lo <= 0.1 * r and p1 == "up":
        add("Gravestone doji", "bearish", 1)
    elif doji:
        add("Doji", "neutral", 1)
    if b <= r / 3 and r >= 0.8 * atr_v:  # pin bars must be meaningful candles, not tiny noise
        if c1.lo >= r * 2 / 3:
            add("Bullish pin bar", "bullish", 1)
        elif c1.up >= r * 2 / 3:
            add("Bearish pin bar", "bearish", 1)
    if 0.1 * r < b <= 0.3 * r and c1.up > b and c1.lo > b:
        add("Spinning top", "neutral", 1)
    if c1.h < c2.h and c1.l > c2.l:
        add("Inside bar", "neutral", 2)
    if c1.h > c2.h and c1.l < c2.l:
        add("Outside bar", "neutral", 2)
    return out
