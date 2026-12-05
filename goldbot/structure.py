"""Market structure on CLOSED candles.

Swings are fractals (a bar that is the extreme of k bars each side) and are only used once
confirmed (k later bars exist), so nothing here looks into the future.

Provides: swing trend (HH/HL, LH/LL), BOS / CHoCH, strong support & resistance (>= 2 touches),
breakout (close beyond a strong level by >= 0.2 ATR), breakout-retest, bounce/rejection at a
strong level, liquidity sweeps, equal highs/lows, fair value gaps, order blocks, Fibonacci
retracement of the last leg, range detection.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

K = 3                 # fractal half-width
LOOKBACK = 200
BREAK_ATR = 0.2       # a breakout must close this far beyond the level
TOUCH_ATR = 0.25      # "touching" a level
EVENT_WINDOW = 10     # BOS/CHoCH/breakout must have happened within this many bars


@dataclass
class Level:
    price: float
    touches: int


@dataclass
class Structure:
    trend: str = "sideways"                  # swing trend: bullish / bearish / sideways
    swing_highs: list[tuple[int, float]] = field(default_factory=list)  # (bar index, price)
    swing_lows: list[tuple[int, float]] = field(default_factory=list)
    support: float | None = None             # nearest strong level below price
    resistance: float | None = None
    support_touches: int = 0
    resistance_touches: int = 0
    bos: str | None = None                   # "bullish"/"bearish" break of structure (recent)
    choch: str | None = None                 # change of character (break against prior trend)
    breakout: str | None = None              # this candle closed through a strong level
    retest: str | None = None                # this candle retested a recently broken level
    bounce: str | None = None                # bullish = bounce at support, bearish = rejection at resistance
    sweep: str | None = None                 # bullish = swept lows and closed back above
    equal_highs: float | None = None
    equal_lows: float | None = None
    fvg: list[dict] = field(default_factory=list)          # unfilled gaps, newest first
    order_block: dict | None = None
    fib: dict | None = None
    in_range: bool = False
    range_high: float | None = None
    range_low: float | None = None
    momentum: str = "weak"
    momentum_dir: str = "flat"

    def summary(self) -> dict:
        d = asdict(self)
        d["swing_highs"] = [round(p, 2) for _, p in self.swing_highs[-4:]]
        d["swing_lows"] = [round(p, 2) for _, p in self.swing_lows[-4:]]
        return d


def find_swings(high: np.ndarray, low: np.ndarray, k: int = K):
    highs, lows = [], []
    for i in range(k, len(high) - k):
        # strict on the left, non-strict on the right: an equal-high plateau yields ONE swing (its first bar)
        if high[i] > high[i - k:i].max() and high[i] >= high[i + 1:i + k + 1].max():
            highs.append((i, float(high[i])))
        if low[i] < low[i - k:i].min() and low[i] <= low[i + 1:i + k + 1].min():
            lows.append((i, float(low[i])))
    return highs, lows


def cluster_levels(prices: list[float], tolerance: float) -> list[Level]:
    if not prices:
        return []
    prices = sorted(prices)
    groups = [[prices[0]]]
    for p in prices[1:]:
        if p - groups[-1][-1] <= tolerance:
            groups[-1].append(p)
        else:
            groups.append([p])
    return [Level(float(np.mean(g)), len(g)) for g in groups]


def _swing_trend(sh, sl) -> str:
    if len(sh) >= 2 and len(sl) >= 2:
        if sh[-1][1] > sh[-2][1] and sl[-1][1] > sl[-2][1]:
            return "bullish"
        if sh[-1][1] < sh[-2][1] and sl[-1][1] < sl[-2][1]:
            return "bearish"
    return "sideways"


def analyze_structure(df: pd.DataFrame, atr_value: float, adx_value: float | None = None) -> Structure:
    """df: closed candles; the last row is the candle that just closed."""
    w = df.iloc[-LOOKBACK:].reset_index(drop=True)
    n = len(w)
    h, l, c, o = (w[x].to_numpy(dtype=float) for x in ("high", "low", "close", "open"))
    atr_v = max(float(atr_value), 1e-9)
    st = Structure()
    if n < 2 * K + 5:
        return st

    # Swings are found on bars before the last one so the last candle can break them.
    sh, sl = find_swings(h[:-1], l[:-1])
    st.swing_highs, st.swing_lows = sh, sl
    price, last, prev = c[-1], n - 1, n - 2

    # Trend before the recent window, and BOS / CHoCH within the window
    start = n - EVENT_WINDOW
    sh_before = [s for s in sh if s[0] + K < start]
    sl_before = [s for s in sl if s[0] + K < start]
    prior_trend = _swing_trend(sh_before, sl_before)
    st.trend = _swing_trend(sh, sl)
    # A FRESH break: one of the last 3 closes crossed the latest confirmed swing (previous close did not).
    up_break = dn_break = False
    for j in range(n - 3, n):
        conf_h = [s for s in sh if s[0] + K < j]
        conf_l = [s for s in sl if s[0] + K < j]
        if conf_h and c[j] > conf_h[-1][1] >= c[j - 1]:
            up_break = True
        if conf_l and c[j] < conf_l[-1][1] <= c[j - 1]:
            dn_break = True
    if up_break and not dn_break:
        st.bos = "bullish"
        st.choch = "bullish" if prior_trend == "bearish" else None
    elif dn_break and not up_break:
        st.bos = "bearish"
        st.choch = "bearish" if prior_trend == "bullish" else None

    # Strong levels (>= 2 swing touches)
    levels = cluster_levels([p for _, p in sh] + [p for _, p in sl], 0.5 * atr_v)
    strong = [lv for lv in levels if lv.touches >= 2]
    below = [lv for lv in strong if lv.price < price]
    above = [lv for lv in strong if lv.price > price]
    if below:
        s = max(below, key=lambda x: x.price)
        st.support, st.support_touches = s.price, s.touches
    if above:
        r = min(above, key=lambda x: x.price)
        st.resistance, st.resistance_touches = r.price, r.touches

    for lv in strong:
        L = lv.price
        if c[prev] <= L and c[last] >= L + BREAK_ATR * atr_v:
            st.breakout = "bullish"
        elif c[prev] >= L and c[last] <= L - BREAK_ATR * atr_v:
            st.breakout = "bearish"
        # Retest: broke within the window, now touched from the other side and held.
        seg = c[start:prev]
        if len(seg) and seg.max() >= L + BREAK_ATR * atr_v and c[start - 1] < L:
            if l[last] <= L + TOUCH_ATR * atr_v and c[last] > L and c[last] > o[last]:
                st.retest = "bullish"
        if len(seg) and seg.min() <= L - BREAK_ATR * atr_v and c[start - 1] > L:
            if h[last] >= L - TOUCH_ATR * atr_v and c[last] < L and c[last] < o[last]:
                st.retest = "bearish"

    rng_last = max(h[last] - l[last], 1e-9)
    lower_wick = (min(o[last], c[last]) - l[last]) / rng_last
    upper_wick = (h[last] - max(o[last], c[last])) / rng_last
    # Bounce/rejection needs a visible rejection wick (>= 40% of the candle), not just proximity.
    if st.support is not None and abs(l[last] - st.support) <= TOUCH_ATR * atr_v \
            and c[last] > st.support and c[last] > o[last] and lower_wick >= 0.4:
        st.bounce = "bullish"
    elif st.resistance is not None and abs(h[last] - st.resistance) <= TOUCH_ATR * atr_v \
            and c[last] < st.resistance and c[last] < o[last] and upper_wick >= 0.4:
        st.bounce = "bearish"

    # Liquidity sweep: wick at least 0.1 ATR through the latest swing, close back beyond it by
    # 0.1 ATR, closing in the candle's upper (lower) half.
    if sl and l[last] < sl[-1][1] - 0.1 * atr_v and c[last] > sl[-1][1] + 0.1 * atr_v and lower_wick >= 0.5:
        st.sweep = "bullish"
    elif sh and h[last] > sh[-1][1] + 0.1 * atr_v and c[last] < sh[-1][1] - 0.1 * atr_v and upper_wick >= 0.5:
        st.sweep = "bearish"

    if len(sh) >= 2 and abs(sh[-1][1] - sh[-2][1]) <= 0.1 * atr_v:
        st.equal_highs = round((sh[-1][1] + sh[-2][1]) / 2, 2)
    if len(sl) >= 2 and abs(sl[-1][1] - sl[-2][1]) <= 0.1 * atr_v:
        st.equal_lows = round((sl[-1][1] + sl[-2][1]) / 2, 2)

    # Fair value gaps in the last 30 bars that price has not filled since
    for i in range(max(2, n - 30), n):
        if l[i] > h[i - 2] and (i + 1 >= n or l[i + 1:].min() > h[i - 2]):
            st.fvg.append({"type": "bullish", "top": round(l[i], 2), "bottom": round(h[i - 2], 2)})
        if h[i] < l[i - 2] and (i + 1 >= n or h[i + 1:].max() < l[i - 2]):
            st.fvg.append({"type": "bearish", "top": round(l[i - 2], 2), "bottom": round(h[i], 2)})
    st.fvg = st.fvg[::-1][:3]

    # Order block: last opposite candle before the impulse that made the recent BOS
    if st.bos:
        rng = range(n - 1, max(start - 10, 0), -1)
        want_bear = st.bos == "bullish"
        for i in rng:
            if (c[i] < o[i]) == want_bear and c[i] != o[i]:
                st.order_block = {"type": st.bos, "high": round(h[i], 2), "low": round(l[i], 2)}
                break

    # Fibonacci retracement of the latest leg
    if sh and sl:
        hi_i, hi_p = sh[-1]
        lo_i, lo_p = sl[-1]
        if hi_p > lo_p:
            up_leg = lo_i < hi_i
            levels_f = {f"{r:.3f}": round(hi_p - r * (hi_p - lo_p), 2) if up_leg else round(lo_p + r * (hi_p - lo_p), 2)
                        for r in (0.382, 0.5, 0.618)}
            st.fib = {"leg": "up" if up_leg else "down", "from": round(lo_p if up_leg else hi_p, 2),
                      "to": round(hi_p if up_leg else lo_p, 2), "levels": levels_f}

    # Range: weak trend strength and price contained in a band
    seg_h, seg_l = h[-50:].max(), l[-50:].min()
    st.range_high, st.range_low = round(seg_h, 2), round(seg_l, 2)
    st.in_range = bool(adx_value is not None and not np.isnan(adx_value) and adx_value < 18
                       and (seg_h - seg_l) < 8 * atr_v)

    if n > 10:
        move = (price - c[-11]) / atr_v
        st.momentum_dir = "up" if move > 0 else "down" if move < 0 else "flat"
        st.momentum = "strong" if abs(move) > 2 else "moderate" if abs(move) > 1 else "weak"
    return st
