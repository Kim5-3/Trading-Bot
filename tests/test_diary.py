import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from goldbot import diary
from goldbot.db import Database
from tests.test_engine import make, no_network  # noqa: F401  (fixture: no downloads)

WED = datetime(2026, 11, 25, 14, 3, tzinfo=timezone.utc)
BUY5 = ["Trend: price > EMA20", "Higher timeframe (H4) bullish", "Momentum: MACD", "Structure: BOS", "Trigger: Engulfing"]


def A(direction="BUY", score=5, blockers=(), reasons=None):
    r = reasons if reasons is not None else BUY5[:score]
    return SimpleNamespace(direction=direction, score=score, blockers=list(blockers),
                           bull_reasons=r if direction == "BUY" else [], bear_reasons=r if direction == "SELL" else [])


def test_classify_every_kind():
    assert diary.classify(A(), "BUY", None, True, 5)["kind"] == "signal"
    nt = diary.classify(A(), "NO TRADE", "NO TRADE – RISK LIMIT EXCEEDED", True, 5)
    assert nt["kind"] == "no_trade" and "RISK" in nt["reason"]
    assert diary.classify(A(), "BUY", None, False, 5)["kind"] == "late"
    htf = diary.classify(A(blockers=["Against the higher timeframe (H4 bearish)"]), "WAIT", None, True, 5)
    assert htf["kind"] == "htf" and "H4" in htf["reason"]
    flt = diary.classify(A(blockers=["Abnormal volatility: last candle range"]), "WAIT", None, True, 5)
    assert flt["kind"] == "filter"
    near = diary.classify(A(score=4), "WAIT", None, True, 5)
    assert near["kind"] == "near" and near["missing"] == "Location (breakout/retest/bounce/sweep), Trigger candle"
    assert diary.classify(A(score=2), "WAIT", None, True, 5)["kind"] == "weak"
    tie = diary.classify(A(direction=None, score=3, reasons=[]), "WAIT", None, True, 5)
    assert tie["kind"] == "weak" and "tied" in tie["reason"]


def test_summary_and_headline():
    rows = [{"kind": "weak", "timeframe": "H1", "candle_time": "t1", "direction": "BUY", "score": 2},
            {"kind": "near", "missing": "Trigger candle", "timeframe": "H1", "candle_time": "t2", "direction": "SELL", "score": 4},
            {"kind": "near", "missing": "Momentum (MACD + RSI), Trigger candle", "timeframe": "H1", "candle_time": "t3",
             "direction": "BUY", "score": 4},
            {"kind": "htf", "reason": "Against the higher timeframe (H4 bearish)", "timeframe": "H1", "candle_time": "t4",
             "direction": "BUY", "score": 5}]
    sm = diary.summary(rows)
    assert sm["checked"] == 4 and sm["counts"]["near"] == 2 and sm["most_missing"] == "Trigger candle"
    assert sm["headline"] == ("No signal: 1 of 4 candles had 5+ votes – 2 close calls (4/6), "
                              "1 against the higher-timeframe trend. Most often missing: Trigger candle")
    assert [r["candle_time"] for r in sm["recent"]] == ["t4", "t3", "t2"]      # newest first, no weak rows
    assert diary.summary([])["headline"] == "No candles checked yet"
    one = diary.summary([{"kind": "signal"}, {"kind": "weak"}])
    assert one["headline"].startswith("1 signal from 2 candles checked")


def test_candle_logged_once_and_old_rows_dropped(tmp_path):
    db = Database(tmp_path / "t.db")
    row = {"timeframe": "H1", "candle_time": "2026-11-25T13:00:00+00:00", "checked_at": "2026-11-25T14:03:00+00:00",
           "direction": "BUY", "score": 4, "kind": "near", "reason": None, "missing": "Trigger candle"}
    assert db.log_candle(row)
    assert not db.log_candle({**row, "kind": "weak", "checked_at": "2026-11-25T14:18:00+00:00"})   # first verdict wins
    assert db.candle_log("2026-11-25")[0]["kind"] == "near"
    db.log_candle({**row, "candle_time": "2027-02-01T00:00:00+00:00", "checked_at": "2027-02-01T01:00:00+00:00"})
    assert [r["candle_time"][:4] for r in db.candle_log("2000")] == ["2027"]                    # > 60 days: dropped


def test_engine_publishes_why_no_signal(tmp_path):
    s, src, db, n, eng = make(tmp_path, timeframes=["H1"], primary_timeframe="H1", account_balance=100_000)
    for k in range(3):                                   # three runs, same H1 candle: logged once
        t = WED + timedelta(minutes=5 * k)
        src.now = t
        eng.run_once(t)
    later = WED + timedelta(hours=1)
    src.now = later
    eng.run_once(later)
    st = json.loads((tmp_path / "data" / "status.json").read_text(encoding="utf-8"))
    d = st["diary"]
    assert d["day"]["checked"] == 2 and d["week"]["checked"] == 2
    assert sum(d["day"]["counts"].values()) == 2 and d["day"]["headline"]


def test_daily_and_weekly_reports_say_why(tmp_path):
    s, src, db, n, eng = make(tmp_path, timeframes=["H1"], primary_timeframe="H1", account_balance=100_000)
    db.log_candle({"timeframe": "H1", "candle_time": "2026-12-04T10:00:00+00:00", "checked_at": "2026-12-04T11:03:00+00:00",
                   "direction": "SELL", "score": 4, "kind": "near", "reason": None, "missing": "Trigger candle"})
    fri = datetime(2026, 12, 4, 21, 5, tzinfo=timezone.utc)
    src.now = fri
    eng.run_once(fri)
    daily = [m for m in n.sent if "Daily summary" in m]
    assert len(daily) == 1 and "Candles today:" in daily[0] and "close call" in daily[0]
    sun = datetime(2026, 12, 6, 20, 15, tzinfo=timezone.utc)
    eng.run_once(sun)
    weekly = [m for m in n.sent if "Weekly report" in m][0]
    assert "Why no signals:" in weekly and "• Fri 04 Dec 10:00 H1 SELL 4/6 – missing Trigger candle" in weekly
