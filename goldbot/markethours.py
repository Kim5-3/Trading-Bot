"""Spot-gold trading hours (shared by the engine and the data-quality checks)."""
from __future__ import annotations

from datetime import datetime

import pandas as pd


def market_state(now: datetime) -> str:
    """Spot-gold hours in New York time (daylight saving handled): closed Fri 17:00 -> Sun 18:00,
    daily break 17:00-18:00."""
    et = pd.Timestamp(now).tz_convert("America/New_York")
    wd, h = et.weekday(), et.hour
    if (wd == 4 and h >= 17) or wd == 5 or (wd == 6 and h < 18):
        return "closed"
    if h == 17:
        return "break"
    return "open"
