import numpy as np
import pandas as pd
import pytest

from goldbot.config import Settings
from goldbot.indicators import add_indicators
from goldbot.regime import LABELS, add_regime, aligned, describe


def candles(closes, spread=None):
    closes = np.asarray(closes, dtype=float)
    hl = spread if spread is not None else np.full(len(closes), 1.0)
    t = pd.date_range("2025-01-06", periods=len(closes), freq="h", tz="UTC")
    return pd.DataFrame({"time": t, "open": closes, "high": closes + hl / 2, "low": closes - hl / 2,
                         "close": closes, "volume": 0.0})


def test_steady_rise_is_trend_up_and_fall_is_trend_down():
    n = 400
    rng = np.random.default_rng(1)
    up = 2000 + np.arange(n) * 1.0 + rng.normal(0, 0.3, n)
    assert describe(add_indicators(candles(up)))["key"] == "trend_up"
    down = 3000 - np.arange(n) * 1.0 + rng.normal(0, 0.3, n)
    assert describe(add_indicators(candles(down)))["key"] == "trend_down"


def test_sideways_noise_is_range_or_squeeze_not_trend():
    rng = np.random.default_rng(2)
    flat = 2000 + rng.normal(0, 2.0, 400)
    key = describe(add_indicators(candles(flat)))["key"]
    assert key in ("range", "squeeze", "transition")


def test_huge_last_candle_is_volatile():
    rng = np.random.default_rng(3)
    c = 2000 + np.cumsum(rng.normal(0, 1.0, 400))
    spread = np.full(400, 2.0)
    spread[-1] = 60.0
    info = describe(add_indicators(candles(c, spread)))
    assert info["key"] == "volatile" and info["volatility"] == "high"
    assert info["label"] == LABELS["volatile"] and info["meaning"]


def test_no_look_ahead():
    rng = np.random.default_rng(4)
    df = add_indicators(candles(2000 + np.cumsum(rng.normal(0, 1.0, 500))))
    full = add_regime(df)
    part = add_regime(df.iloc[:400])
    assert (full["regime"].iloc[:400].values == part["regime"].values).all()


def test_short_history_is_unknown():
    assert describe(add_indicators(candles(np.linspace(2000, 2010, 30))))["key"] == "unknown"


def test_alignment():
    assert aligned("trend_up", "BUY") == "with" and aligned("trend_up", "SELL") == "against"
    assert aligned("trend_down", "BUY") == "against" and aligned("range", "BUY") == "neutral"


def test_block_regimes_config_and_filter():
    from goldbot.config import validate
    from goldbot.signals import Analysis, quality_filters
    s = Settings(block_regimes=["volatile"])
    validate(s)
    with pytest.raises(ValueError):
        validate(Settings(block_regimes=["stormy"]))
    a = Analysis(timeframe="H1", candle_time="2025-01-06T10:00:00+00:00", close=2000, action="BUY", grade="strong",
                 score=5, direction="BUY", bull_score=5, bear_score=0, regime="volatile",
                 regime_info={"label": "High volatility"}, indicators={"adx": 30, "atr": 5, "ema20": 1999})
    assert any("Regime filter: High volatility" in x for x in quality_filters(a, s, "2025-01-06T11:00:00+00:00"))
    a.regime = "trend_up"
    assert not any("Regime" in x for x in quality_filters(a, s, "2025-01-06T11:00:00+00:00"))


def test_fast_last_row_matches_full_calculation():
    rng = np.random.default_rng(5)
    c = 2000 + np.cumsum(rng.normal(0, 1.5, 900))
    spread = np.abs(rng.normal(2.0, 1.5, 900)) + 0.2
    spread[::97] = 25.0
    df = add_indicators(candles(c, spread))
    full = add_regime(df)
    seen = set()
    for i in range(60, 900, 7):
        info = describe(df.iloc[max(0, i - 260):i + 1])
        assert info["key"] == full["regime"].iloc[i], i
        assert info["volatility"] == full["vol_level"].iloc[i], i
        seen.add(info["key"])
    assert {"volatile", "trend_up", "trend_down"} <= seen or len(seen) >= 4
