"""Chart pattern detection from confirmed swing points (closed candles only).

A pattern is CONFIRMED only when the last closed candle (or one of the last 3) closes beyond the
pattern's breakout line by >= 0.2 ATR. Unconfirmed shapes are reported as "forming" and never
add to a signal's score. Tolerances scale with ATR so they work on every timeframe.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .structure import find_swings

CONFIRM_BARS = 3
BREAK_ATR = 0.2


@dataclass
class ChartPattern:
    name: str
    direction: str       # direction of the expected move after confirmation
    status: str          # "forming" / "confirmed"
    level: float         # neckline / breakout line at the last bar
    invalidation: float  # a close beyond this invalidates the pattern

    def to_dict(self):
        return {"name": self.name, "direction": self.direction, "status": self.status,
                "level": round(self.level, 2), "invalidation": round(self.invalidation, 2)}


PATTERN_RULES = {
    "Double top": "two swing highs within 0.5 ATR, a swing low >= 1.5 ATR below between them; confirmed on close below that low",
    "Double bottom": "mirror of double top",
    "Triple top": "three swing highs within 0.6 ATR; confirmed on close below the lower of the two lows between",
    "Triple bottom": "mirror of triple top",
    "Head and shoulders": "three highs, middle >= 0.5 ATR above both shoulders, shoulders within 1 ATR; confirmed on close below the neckline (line through the two lows)",
    "Inverse head and shoulders": "mirror of head and shoulders",
    "Ascending triangle": "flat highs (within 0.3 ATR) and rising lows; confirmed on close above the highs",
    "Descending triangle": "flat lows and falling highs; confirmed on close below the lows",
    "Symmetrical triangle": "falling highs and rising lows; direction = breakout side",
    "Rising wedge": "rising highs and lows converging (lows rising faster); confirmed on close below the lower line",
    "Falling wedge": "mirror of rising wedge; confirmed on close above the upper line",
    "Rectangle": "flat highs and flat lows (within 0.3 ATR each); direction = breakout side",
    "Bull flag": "pole >= 3 ATR up within 10 bars, then 4-15 bars drifting down retracing <= 50%; confirmed on close above the flag high",
    "Bear flag": "mirror of bull flag",
    "Cup and handle": "two rim highs within 1 ATR >= 15 bars apart, cup depth >= 3 ATR, handle pullback <= 1/3 of depth; confirmed on close above the rim",
}


def _pivots(h, l):
    """Alternating swing high/low sequence: list of (index, price, 'H'|'L')."""
    sh, sl = find_swings(h, l)
    piv = sorted([(i, p, "H") for i, p in sh] + [(i, p, "L") for i, p in sl])
    out = []
    for p in piv:
        if out and out[-1][2] == p[2]:
            keep_new = (p[1] > out[-1][1]) if p[2] == "H" else (p[1] < out[-1][1])
            if keep_new:
                out[-1] = p
        else:
            out.append(p)
    return out


def _line(p1, p2, x):
    (x1, y1), (x2, y2) = p1, p2
    if x2 == x1:
        return y2
    return y1 + (y2 - y1) * (x - x1) / (x2 - x1)


def _broke(c, level_fn, direction, atr_v, n):
    """Did one of the last CONFIRM_BARS closes break the line (and the bar before not)?"""
    for i in range(n - CONFIRM_BARS, n):
        lv = level_fn(i)
        if direction == "bullish" and c[i] >= lv + BREAK_ATR * atr_v and c[i - 1] < lv + BREAK_ATR * atr_v:
            return True
        if direction == "bearish" and c[i] <= lv - BREAK_ATR * atr_v and c[i - 1] > lv - BREAK_ATR * atr_v:
            return True
    return False


def detect_chart_patterns(df: pd.DataFrame, atr_value: float, lookback: int = 150) -> list[ChartPattern]:
    w = df.iloc[-lookback:].reset_index(drop=True)
    n = len(w)
    if n < 40:
        return []
    h, l, c = (w[x].to_numpy(dtype=float) for x in ("high", "low", "close"))
    a = max(float(atr_value), 1e-9)
    piv = _pivots(h[:-1], l[:-1])
    found: list[ChartPattern] = []

    def add(name, direction, level_fn, invalidation):
        status = "confirmed" if _broke(c, level_fn, direction, a, n) else "forming"
        lv = level_fn(n - 1)
        # forming patterns already broken the other way are dropped
        if status == "forming" and ((direction == "bullish" and c[-1] < invalidation) or
                                    (direction == "bearish" and c[-1] > invalidation)):
            return
        found.append(ChartPattern(name, direction, status, float(lv), float(invalidation)))

    highs = [p for p in piv if p[2] == "H"]
    lows = [p for p in piv if p[2] == "L"]

    # Double / triple tops & bottoms and head & shoulders use the last 5 pivots
    if len(piv) >= 3:
        x, y, z = piv[-3:]
        if x[2] == "H" and z[2] == "H" and abs(x[1] - z[1]) <= 0.5 * a and min(x[1], z[1]) - y[1] >= 1.5 * a:
            add("Double top", "bearish", lambda i, v=y[1]: v, max(x[1], z[1]))
        if x[2] == "L" and z[2] == "L" and abs(x[1] - z[1]) <= 0.5 * a and y[1] - max(x[1], z[1]) >= 1.5 * a:
            add("Double bottom", "bullish", lambda i, v=y[1]: v, min(x[1], z[1]))
    if len(piv) >= 5:
        p = piv[-5:]
        if p[0][2] == "H":
            h1, l1, h2, l2, h3 = (q[1] for q in p)
            if max(h1, h2, h3) - min(h1, h2, h3) <= 0.6 * a and min(h1, h2, h3) - min(l1, l2) >= 1.5 * a:
                add("Triple top", "bearish", lambda i, v=min(l1, l2): v, max(h1, h2, h3))
            elif h2 >= max(h1, h3) + 0.5 * a and abs(h1 - h3) <= 1.0 * a:
                neck = lambda i, a1=(p[1][0], l1), a2=(p[3][0], l2): _line(a1, a2, i)
                add("Head and shoulders", "bearish", neck, h2)
        else:
            l1, h1, l2, h2, l3 = (q[1] for q in p)
            if max(l1, l2, l3) - min(l1, l2, l3) <= 0.6 * a and max(h1, h2) - max(l1, l2, l3) >= 1.5 * a:
                add("Triple bottom", "bullish", lambda i, v=max(h1, h2): v, min(l1, l2, l3))
            elif l2 <= min(l1, l3) - 0.5 * a and abs(l1 - l3) <= 1.0 * a:
                neck = lambda i, a1=(p[1][0], h1), a2=(p[3][0], h2): _line(a1, a2, i)
                add("Inverse head and shoulders", "bullish", neck, l2)

    # Triangles, wedges, rectangle: last two highs and two lows
    if len(highs) >= 2 and len(lows) >= 2:
        (hx1, hy1, _), (hx2, hy2, _) = highs[-2:]
        (lx1, ly1, _), (lx2, ly2, _) = lows[-2:]
        dh, dl = hy2 - hy1, ly2 - ly1
        flat_h, flat_l = abs(dh) <= 0.3 * a, abs(dl) <= 0.3 * a
        upper = lambda i: _line((hx1, hy1), (hx2, hy2), i)
        lower = lambda i: _line((lx1, ly1), (lx2, ly2), i)
        if upper(n - 1) > lower(n - 1):
            if flat_h and dl > 0.3 * a:
                add("Ascending triangle", "bullish", upper, lower(n - 1))
            elif flat_l and dh < -0.3 * a:
                add("Descending triangle", "bearish", lower, upper(n - 1))
            elif dh < -0.3 * a and dl > 0.3 * a:
                side = "bullish" if c[-1] > (upper(n - 1) + lower(n - 1)) / 2 else "bearish"
                add("Symmetrical triangle", side, upper if side == "bullish" else lower,
                    lower(n - 1) if side == "bullish" else upper(n - 1))
            elif dh > 0.3 * a and dl > dh:
                add("Rising wedge", "bearish", lower, upper(n - 1))
            elif dl < -0.3 * a and dh < dl:
                add("Falling wedge", "bullish", upper, lower(n - 1))
            elif flat_h and flat_l and hy2 - ly2 >= 1.5 * a:
                side = "bullish" if c[-1] > (hy2 + ly2) / 2 else "bearish"
                add("Rectangle", side, (lambda i: max(hy1, hy2)) if side == "bullish" else (lambda i: min(ly1, ly2)),
                    min(ly1, ly2) if side == "bullish" else max(hy1, hy2))

    # Flags: a sharp pole then a short counter-drift
    for flag_len in range(4, 16):
        ps = n - 1 - flag_len  # pole end
        if ps - 10 < 0:
            break
        pole = c[ps] - c[ps - 10]
        flag_hi, flag_lo = h[ps + 1:n - 1].max(initial=-np.inf), l[ps + 1:n - 1].min(initial=np.inf)
        if pole >= 3 * a and c[ps] - flag_lo <= 0.5 * pole and c[n - 2] < c[ps]:
            add("Bull flag", "bullish", lambda i, v=flag_hi: v, flag_lo)
            break
        if pole <= -3 * a and flag_hi - c[ps] <= 0.5 * -pole and c[n - 2] > c[ps]:
            add("Bear flag", "bearish", lambda i, v=flag_lo: v, flag_hi)
            break

    # Cup and handle
    if len(highs) >= 2:
        (r1x, r1, _), (r2x, r2, _) = highs[-2:]
        if r2x - r1x >= 15 and abs(r1 - r2) <= 1.0 * a:
            bottom = l[r1x:r2x + 1].min()
            depth = min(r1, r2) - bottom
            handle_low = l[r2x:n - 1].min() if r2x < n - 1 else r2
            if depth >= 3 * a and (r2 - handle_low) <= depth / 3:
                add("Cup and handle", "bullish", lambda i, v=max(r1, r2): v, handle_low)

    return found
