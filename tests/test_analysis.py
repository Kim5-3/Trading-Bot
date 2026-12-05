import math

import numpy as np
import pandas as pd
import pytest

from goldbot.chartpatterns import detect_chart_patterns
from goldbot.indicators import add_indicators, adx, atr, ema, rsi
from goldbot.patterns import PATTERN_RULES, detect_patterns
from goldbot.signals import analyze, htf_trend
from goldbot.structure import analyze_structure
from tests.helpers import candles, path


# ---------------------------------------------------------------- indicators
def test_ema_recursion():
    s = pd.Series(np.arange(1, 31, dtype=float))
    e = ema(s, 10)
    assert math.isnan(e.iloc[8]) and not math.isnan(e.iloc[9])
    assert e.iloc[-1] == pytest.approx(e.iloc[-2] + 2 / 11 * (30 - e.iloc[-2]))


def test_rsi_edge_cases():
    assert rsi(pd.Series(np.arange(100, 140, dtype=float))).iloc[-1] == pytest.approx(100)
    assert rsi(pd.Series([100.0] * 40)).iloc[-1] == pytest.approx(50)  # flat = neutral (audit fix 3.12)
    r = rsi(pd.Series(100 + np.random.default_rng(1).standard_normal(400).cumsum())).dropna()
    assert ((r >= 0) & (r <= 100)).all()


def test_atr_and_adx():
    df = candles([(100, 101, 99, 100)] * 60)
    assert atr(df).iloc[-1] == pytest.approx(2.0)
    trend = candles(path([100, 160], bars_per_leg=120))
    a, plus, minus = adx(trend)
    assert a.iloc[-1] > 40 and plus.iloc[-1] > minus.iloc[-1]


# ---------------------------------------------------------------- candle patterns
def ind(rows):
    return add_indicators(candles(rows))


def names(rows):
    return [p.name for p in detect_patterns(ind(rows))]


DECLINE = path([120, 106], bars_per_leg=10)
ADVANCE = path([100, 114], bars_per_leg=10)


def test_every_requested_candle_pattern_has_a_rule():
    requested = ["Bullish engulfing", "Hammer", "Inverted hammer", "Morning star", "Three white soldiers",
                 "Piercing line", "Bullish harami", "Tweezer bottom", "Dragonfly doji", "Bearish engulfing",
                 "Shooting star", "Hanging man", "Evening star", "Three black crows", "Dark cloud cover",
                 "Bearish harami", "Tweezer top", "Gravestone doji", "Doji", "Spinning top", "Inside bar", "Outside bar"]
    assert set(requested) <= set(PATTERN_RULES)


def test_engulfing():
    assert "Bullish engulfing" in names(DECLINE + [(106, 106.2, 104.8, 105), (104.9, 107.5, 104.7, 107.2)])
    assert "Bearish engulfing" in names(ADVANCE + [(114, 115.2, 113.9, 115), (115.1, 115.3, 112.5, 112.8)])


def test_hammer_vs_hanging_man_depends_on_context():
    hammer = (106, 106.3, 102.0, 106.25)
    assert "Hammer" in names(DECLINE + [hammer])
    assert "Hanging man" in names(ADVANCE + [(114, 114.3, 110.0, 114.25)])


def test_morning_star_and_evening_star():
    ms = DECLINE + [(106, 106.2, 102.8, 103), (103, 103.4, 102.6, 103.1), (103.1, 105.6, 103.0, 105.4)]
    assert "Morning star" in names(ms)
    es = ADVANCE + [(114, 117.2, 113.8, 117), (117, 117.4, 116.6, 116.9), (116.9, 117.0, 114.4, 114.6)]
    assert "Evening star" in names(es)


def test_three_soldiers_and_crows():
    base = path([100, 100.5], bars_per_leg=12)
    soldiers = base + [(100.5, 102.1, 100.4, 102), (101.5, 103.6, 101.4, 103.5), (103, 105.1, 102.9, 105)]
    assert "Three white soldiers" in names(soldiers)
    crows = base + [(100.5, 100.6, 98.9, 99), (99.5, 99.6, 97.4, 97.5), (98, 98.1, 95.9, 96)]
    assert "Three black crows" in names(crows)


def test_doji_inside_outside():
    flat = path([100, 100.2], bars_per_leg=12)
    assert "Doji" in names(flat + [(100, 101, 99, 100.05)])
    assert "Inside bar" in names(flat + [(100, 102, 98, 101), (100.5, 101.5, 99, 100.8)])
    assert "Outside bar" in names(flat + [(100, 100.5, 99.8, 100.2), (100.1, 101.5, 98.5, 99.0)])


# ---------------------------------------------------------------- chart patterns
def confirmed_somewhere(rows, wanted):
    df = ind(rows)
    for j in range(60, len(df) + 1):
        w = df.iloc[:j]
        for cp in detect_chart_patterns(w, float(w["atr"].iloc[-1])):
            if cp.name == wanted and cp.status == "confirmed":
                return cp
    return None


def test_double_top_confirmed_on_neckline_break():
    rows = path([100, 101, 100.5] * 6 + [100, 110, 104, 110, 98], bars_per_leg=8)
    cp = confirmed_somewhere(rows, "Double top")
    assert cp and cp.direction == "bearish" and 103 < cp.level < 105


def test_inverse_head_and_shoulders():
    rows = path([110, 109, 110] * 6 + [110, 102, 106, 98, 106.2, 102.2, 112], bars_per_leg=8)
    cp = confirmed_somewhere(rows, "Inverse head and shoulders")
    assert cp and cp.direction == "bullish"


def test_ascending_triangle():
    rows = path([100, 101, 100.5] * 6 + [100, 110, 102, 110, 105, 110, 107, 114], bars_per_leg=8)
    cp = confirmed_somewhere(rows, "Ascending triangle")
    assert cp and cp.direction == "bullish"


def test_no_chart_pattern_is_confirmed_without_a_break():
    rows = path([100, 101, 100.5] * 6 + [100, 110, 104, 110, 106], bars_per_leg=8)
    df = ind(rows)
    assert not [c for c in detect_chart_patterns(df, float(df["atr"].iloc[-1])) if c.status == "confirmed"]


# ---------------------------------------------------------------- structure
def test_structure_trend_bos_and_levels():
    rows = path([100, 108, 104, 112, 108, 116, 112, 120, 116.5, 124], bars_per_leg=7)
    df = ind(rows)
    st = analyze_structure(df, float(df["atr"].iloc[-1]), float(df["adx"].iloc[-1]))
    assert st.trend == "bullish"
    # BOS is reported only while fresh: right after the close above the last swing high (120.15)
    j = next(i for i in range(len(df) - 8, len(df)) if df["close"].iloc[i] > 120.15)
    at_break = df.iloc[:j + 1]
    assert analyze_structure(at_break, float(at_break["atr"].iloc[-1])).bos == "bullish"
    later = df.iloc[:j + 5] if j + 5 <= len(df) else None
    if later is not None:
        assert analyze_structure(later, float(later["atr"].iloc[-1])).bos is None


def test_liquidity_sweep():
    rows = path([110, 100, 106, 101, 105], bars_per_leg=8) + [(105, 105.2, 99.2, 104.8)]
    df = ind(rows)
    st = analyze_structure(df, float(df["atr"].iloc[-1]))
    assert st.sweep == "bullish"


# ---------------------------------------------------------------- signals
def test_votes_are_capped_and_htf_blocks():
    rows = path([3900 + i * 0.0 for i in range(2)] + [3900, 3990, 3970, 4010, 3995, 4030], bars_per_leg=60, noise=0.4)
    df = ind(rows)
    htf_bear = add_indicators(candles(path([4200, 3800], bars_per_leg=300), minutes=60))
    a = analyze(df, "M15", htf_bear, "H1")
    assert 0 <= a.bull_score <= 6 and 0 <= a.bear_score <= 6
    assert htf_trend(htf_bear) == "bearish"
    if a.direction == "BUY":
        assert a.action == "WAIT" and any("higher timeframe" in b.lower() for b in a.blockers)


# ---------------------------------------------------------------- quality filters
def _setup(**kw):
    from goldbot.signals import Analysis
    base = dict(timeframe="M15", candle_time="2026-12-07T13:00:00+00:00", close=2010.0, action="BUY",
                grade="strong", score=5, direction="BUY", bull_score=5, bear_score=0,
                bull_reasons=["Trend: price > EMA20 > EMA50 > EMA200", "Momentum: x"],
                indicators={"adx": 25.0, "atr": 4.0, "ema20": 2006.0})
    base.update(kw)
    return Analysis(**base)


def test_quality_filters_default_off():
    from goldbot.config import Settings
    from goldbot.signals import quality_filters
    assert quality_filters(_setup(), Settings(), "2026-12-07T02:00:00+00:00") == []  # Asia allowed by default


def test_quality_filters_each_rule():
    from goldbot.config import Settings
    from goldbot.signals import quality_filters
    asia, london = "2026-12-07T02:00:00+00:00", "2026-12-07T09:00:00+00:00"
    s = Settings(sessions=["London", "London/NY overlap", "New York"])
    assert quality_filters(_setup(), s, london) == []
    assert "Session" in quality_filters(_setup(), s, asia)[0]
    s = Settings(min_adx=30)
    assert "ADX" in quality_filters(_setup(), s, london)[0]
    s = Settings(max_extension_atr=0.5)          # (2010-2006)/4 = 1.0 ATR from EMA20
    assert "stretched" in quality_filters(_setup(), s, london)[0]
    assert quality_filters(_setup(), Settings(max_extension_atr=1.5), london) == []
    s = Settings(require_trend_vote=True)
    assert quality_filters(_setup(), s, london) == []
    assert quality_filters(_setup(bull_reasons=["Momentum: x"]), s, london) == ["EMA trend vote missing"]
