"""Data-quality checks: expected market closures are not 'missing', real holes and price jumps are reported."""
from datetime import datetime, timedelta, timezone

import pandas as pd

from goldbot.markethours import market_state
from goldbot.quality import check


def h1_frame(start, hours, skip=(), jump_at=None, jump=0.0):
    """Continuous H1 candles in open market hours (closures skipped like a real feed)."""
    rows, t, price, i = [], start, 2000.0, 0
    while len(rows) < hours:
        if market_state(t) == "open":
            if i not in skip:
                o = price + (jump if i == jump_at else 0.0)
                rows.append({"time": t, "open": o, "high": o + 2, "low": o - 2, "close": o + 0.5})
                price = o + 0.5
            i += 1
        t += timedelta(hours=1)
    return pd.DataFrame(rows)


MON = datetime(2026, 11, 23, 0, 0, tzinfo=timezone.utc)


def test_weekend_and_daily_break_are_not_missing():
    df = h1_frame(MON, 150)                       # spans the daily breaks and one weekend
    q = check(df, "H1", df["time"].iloc[-1] + timedelta(hours=1))
    assert q["missing_recent"] == 0 and q["warnings"] == []


def test_missing_candles_in_trading_hours_are_reported():
    df = h1_frame(MON, 120, skip={100, 101, 102, 103})
    q = check(df, "H1", df["time"].iloc[-1] + timedelta(hours=1))
    assert q["missing_recent"] == 4 and any("missing" in w for w in q["warnings"])


def test_recent_price_jump_is_flagged_and_old_one_only_listed():
    df = h1_frame(MON, 120, jump_at=118, jump=40.0)   # 40 >> 3 x ATR (~4)
    q = check(df, "H1", df["time"].iloc[-1] + timedelta(hours=1))
    assert q["jumps"] and any("jumped" in w for w in q["warnings"])
    old = h1_frame(MON, 120, jump_at=60, jump=40.0)
    q = check(old, "H1", old["time"].iloc[-1] + timedelta(hours=1))
    assert q["jumps"] and not any("jumped" in w for w in q["warnings"])


def test_status_has_quality_version_and_last_success(tmp_path):
    import json

    from tests.test_engine import WED, make
    s, src, db, n, eng = make(tmp_path)
    eng.run_once(WED)
    st = json.loads((tmp_path / "data" / "status.json").read_text(encoding="utf-8"))
    assert set(st["data_quality"]) >= {"M5", "H1"} and "data_warnings" in st
    assert st["version"].startswith("2026.") and st["last_success_at"].startswith("2026-11-25")
