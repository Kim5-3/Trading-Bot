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
