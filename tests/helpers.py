from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from goldbot.config import Settings

T0 = datetime(2026, 1, 5, tzinfo=timezone.utc)


def candles(rows, minutes=15, start=T0):
    return pd.DataFrame([{"time": start + timedelta(minutes=minutes * i), "open": o, "high": h, "low": l, "close": c,
                          "volume": 1000.0, "spread": 25} for i, (o, h, l, c) in enumerate(rows)])


def path(points, bars_per_leg=6, wick=0.15, noise=0.0, seed=1):
    """Candles following straight legs through `points` (prices)."""
    rng = np.random.default_rng(seed)
    closes = [points[0]]
    for a, b in zip(points, points[1:]):
        closes += list(np.linspace(a, b, bars_per_leg + 1)[1:])
    rows, prev = [], closes[0]
    for c in closes:
        c = c + (rng.normal(0, noise) if noise else 0)
        o = prev
        rows.append((o, max(o, c) + wick, min(o, c) - wick, c))
        prev = c
    return rows


def settings(**kw):
    s = Settings(data_source="demo")
    for k, v in kw.items():
        setattr(s, k, v)
    return s
