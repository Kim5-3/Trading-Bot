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


# ---------------------------------------------------------------- more checks (Dec 2026)
from goldbot.quality import cross_check, quote_check  # noqa: E402

WED = datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc)


def m5_frame(start, n, flat_last=0):
    rows, price = [], 2000.0
    for i in range(n):
        t = start + timedelta(minutes=5 * i)
        if i >= n - flat_last:
            rows.append({"time": t, "open": price, "high": price, "low": price, "close": price})
            continue
        o, c = price, price + (0.4 if i % 3 else -0.3)
        rows.append({"time": t, "open": o, "high": max(o, c) + 0.2, "low": min(o, c) - 0.2, "close": c})
        price = c
    return pd.DataFrame(rows)


def to_h1(m5):
    g = m5.assign(h=pd.to_datetime(m5["time"], utc=True).dt.floor("h")).groupby("h")
    return pd.DataFrame({"time": list(g.groups), "open": g["open"].first().values, "high": g["high"].max().values,
                         "low": g["low"].min().values, "close": g["close"].last().values})


def test_stuck_price_is_flagged_only_after_three_flat_candles():
    now = WED + timedelta(minutes=5 * 60)
    assert not any("stuck" in w for w in check(m5_frame(WED, 60, flat_last=2), "M5", now)["warnings"])
    q = check(m5_frame(WED, 60, flat_last=3), "M5", now)
    assert any("stuck" in w for w in q["warnings"])


def test_forming_flat_candle_is_not_stuck():
    df = m5_frame(WED, 60, flat_last=3)
    now = df["time"].iloc[-1] + timedelta(minutes=2)   # last candle still forming
    assert not any("stuck" in w for w in check(df, "M5", now)["warnings"])


def test_candle_in_the_future_is_flagged():
    df = m5_frame(WED, 60)
    q = check(df, "M5", df["time"].iloc[-1] - timedelta(minutes=30))
    assert any("future" in w for w in q["warnings"])


def test_reopening_gap_is_a_note_not_a_warning():
    fri = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
    df = h1_frame(fri, 30)
    i = int((pd.to_datetime(df["time"], utc=True) > datetime(2026, 11, 29, 22, tzinfo=timezone.utc)).idxmax())
    df.loc[i:, ["open", "high", "low", "close"]] += 15.0     # Sunday reopen 15 above Friday's close
    df = df.iloc[: i + 2]
    q = check(df, "H1", df["time"].iloc[-1] + timedelta(hours=1))
    assert q["warnings"] == [] and q["gap"]["usd"] > 14
    assert len(q["notes"]) == 1 and "reopened" in q["notes"][0] and "above" in q["notes"][0]
    later = h1_frame(fri, 60)                                  # the gap is long past: no note
    assert check(later, "H1", later["time"].iloc[-1] + timedelta(hours=1))["notes"] == []


def test_timeframes_agree_or_are_flagged():
    m5 = m5_frame(WED, 12 * 8)
    h1 = to_h1(m5)
    now = WED + timedelta(hours=8, minutes=1)
    assert cross_check(m5, "M5", h1, "H1", now) == []
    bad = h1.copy()
    bad.loc[5, "high"] += 3.0
    w = cross_check(m5, "M5", bad, "H1", now)
    assert len(w) == 1 and "differs by 3.00" in w[0] and "13:00" in w[0]
    tiny = h1.copy()
    tiny.loc[5, "close"] += 0.2                               # rounding-sized difference: ignored
    assert cross_check(m5, "M5", tiny, "H1", now) == []
    partial = m5.drop(index=[30])                             # an hour with a missing M5 candle is skipped
    assert cross_check(partial, "M5", h1, "H1", now) == []


def test_live_price_vs_last_candle():
    m5 = m5_frame(WED, 60)
    now = m5["time"].iloc[-1] + timedelta(minutes=7)
    last = float(m5["close"].iloc[-1])
    assert quote_check(last + 2, m5, "M5", now) == []
    w = quote_check(last * 1.01, m5, "M5", now)
    assert len(w) == 1 and "1.0% away" in w[0]
