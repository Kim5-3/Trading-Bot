"""Context features for the independent setups must use only past, closed data."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from goldbot.indicators import add_indicators
from goldbot.setups import SETUPS, add_context
from tests.helpers import candles, path


def hourly():
    start = datetime(2026, 11, 23, 0, tzinfo=timezone.utc)          # Monday
    rows = path([100, 130, 110, 140, 120, 150], bars_per_leg=60, noise=0.3)
    return add_context(add_indicators(candles(rows, minutes=60, start=start)), "H1")


def test_previous_day_levels_come_from_the_finished_day_only():
    c = hourly()
    t = pd.to_datetime(c["time"], utc=True)
    day = (t.dt.tz_convert("America/New_York") + pd.Timedelta(hours=7)).dt.date
    days = sorted(day.unique())
    first, second = days[0], days[1]
    assert c.loc[day == first, "pdh"].isna().all()                  # no previous day yet
    assert (c.loc[day == second, "pdh"] == c.loc[day == first, "high"].max()).all()
    assert (c.loc[day == second, "pdl"] == c.loc[day == first, "low"].min()).all()


def test_asian_range_only_after_it_closed():
    c = hourly()
    t = pd.to_datetime(c["time"], utc=True)
    assert c.loc[t.dt.hour < 7, "asia_hi"].isna().all()
    d0 = t.dt.date == t.dt.date.iloc[0]
    expect = c.loc[d0 & (t.dt.hour < 7), "high"].max()
    assert np.allclose(c.loc[d0 & (t.dt.hour >= 7), "asia_hi"], expect)


def test_every_setup_runs_and_returns_valid_output():
    from goldbot.signals import analyze
    c = hourly()
    checked = hits = 0
    for i in range(210, len(c)):
        a = analyze(c.iloc[:i + 1], "H1", None, "H4", require_htf=False)
        r = c.iloc[i].to_dict()
        for name, fn in SETUPS.items():
            hit = fn(a, r)
            assert hit is None or (hit[0] in ("BUY", "SELL") and (hit[1] is None or np.isfinite(hit[1]))), name
            checked += 1
            hits += hit is not None
    assert checked > 1000 and hits > 0


def test_candidate_buy_no_chasing():
    from types import SimpleNamespace

    from goldbot.notifier import format_signal
    from goldbot.setups import SETUPS, no_chasing_buy, six_vote_buy_no_chasing

    def a(direction="BUY", bull=5, close=2010.0, ema20=2000.0, atr=10.0):
        return SimpleNamespace(direction=direction, bull_score=bull, close=close, stop_anchor=1990.0,
                               indicators={"atr": atr, "ema20": ema20})
    assert no_chasing_buy(a())                                   # 1.0 ATR from EMA20
    assert no_chasing_buy(a(close=2015.0))                       # exactly 1.5 ATR
    assert not no_chasing_buy(a(close=2016.0))                   # chasing
    assert not no_chasing_buy(a(bull=4))                         # score too low
    assert not no_chasing_buy(a(direction="SELL"))               # BUY only
    assert six_vote_buy_no_chasing(a(), {}) == ("BUY", 1990.0)
    assert SETUPS["Six-vote BUY (no chasing)"] is six_vote_buy_no_chasing
    analysis = {"timeframe": "H1", "score": 5, "htf": "H4", "htf_trend": "bullish", "bull_reasons": ["x"],
                "bear_reasons": [], "invalidation": []}
    plan = {"direction": "BUY", "entry": 2010.0, "sl": 1990.0, "tp": 2050.0, "sl_basis": "structure",
            "reward_risk": 2, "net_reward_risk": 1.9, "status": "OK", "lots": 0.01, "potential_loss": 20.2,
            "potential_profit": 39.9, "entry_limit": 2016.0}
    assert "⭐" not in format_signal("XAU/USD", analysis, plan, "BUY", None)
    assert "⭐ Matches the best research candidate" in format_signal("XAU/USD", analysis, {**plan, "candidate": True}, "BUY", None)
