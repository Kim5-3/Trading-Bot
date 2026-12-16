from datetime import datetime, timedelta, timezone

from goldbot import checklist as c
from goldbot.config import Settings
from goldbot.notifier import format_signal
from goldbot.risk import NO_TRADE_DAILY, NO_TRADE_RISK, NO_TRADE_ROLLOVER, entry_check

NOW = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
S = Settings()


def sig(**kw):
    base = {"id": 7, "direction": "BUY", "entry": 2000.0, "sl": 1990.0, "tp": 2020.0, "lots": 0.01, "risk_status": "OK",
            "created_at": (NOW - timedelta(minutes=5)).isoformat(), "expires_at": (NOW + timedelta(hours=40)).isoformat(),
            "invalidated_at": None}
    base.update(kw)
    return base


def chk(bid=2000.0, ask=2000.3, sg=None):
    g = sg or sig()
    return entry_check(g["direction"], g["entry"], g["sl"], g["tp"], bid, ask, S.max_entry_chase_r)


def ev(sg=None, ck=None, **kw):
    sg = sg or sig()
    return c.evaluate(sg, ck or chk(sg=sg), S, NOW, spread=0.3, **kw)


def test_new_signal_is_ready_for_manual_review_with_mt5_checks():
    ex = ev(regime="Ranging (sideways)")
    assert ex["status"] == c.READY and ex["can_review"]
    names = [i["check"] for i in ex["items"]]
    assert {"MT5 price", "MT5 spread", "Entry limit", "Stop and target", "News", "Risk", "Market regime"} <= set(names)
    assert all(i["state"] != "fail" for i in ex["items"])


def test_older_signal_is_still_valid():
    ex = ev(sig(created_at=(NOW - timedelta(hours=2)).isoformat()))
    assert ex["status"] == c.STILL_VALID and ex["can_review"]


def test_too_late():
    ex = ev(ck=chk(bid=2005.0, ask=2005.3))
    assert ex["status"] == c.TOO_LATE and not ex["can_review"]
    assert not any(i["check"] == "MT5 price" for i in ex["items"])


def test_invalidated_cases():
    assert ev(sig(invalidated_at=NOW.isoformat(), invalidated_reason="opposite signal"))["status"] == c.INVALIDATED
    assert ev(sig(expires_at=(NOW - timedelta(minutes=1)).isoformat()))["status"] == c.INVALIDATED
    assert ev(ck=chk(bid=1989.0, ask=1989.3))["status"] == c.INVALIDATED     # price through the stop


def test_priority_news_beats_risk_and_late():
    ex = ev(sig(risk_status=NO_TRADE_RISK), ck=chk(bid=2005.0, ask=2005.3), news="US CPI")
    assert ex["status"] == c.NEWS
    assert {i["check"] for i in ex["items"] if i["state"] == "fail"} >= {"News", "Risk", "Entry zone"}


def test_risk_timing_data_and_spread():
    assert ev(sig(risk_status=NO_TRADE_RISK))["status"] == c.RISK
    assert ev(account_block=NO_TRADE_DAILY)["status"] == c.RISK
    assert ev(timing=NO_TRADE_ROLLOVER)["status"] == c.NO_TRADE
    assert ev(stale=True)["status"] == c.DISCREPANCY
    assert ev(data_warnings=["H1: 3 missing candles"])["status"] == c.DISCREPANCY
    sg = sig()
    assert c.evaluate(sg, chk(sg=sg), S, NOW, spread=5.0)["status"] == c.SPREAD   # 5.0 > 25% of a 10.0 stop


def test_telegram_alert_has_status_and_checklist():
    plan = {"direction": "BUY", "entry": 2000.0, "entry_limit": 2003.0, "sl": 1990.0, "sl_basis": "ATR", "tp": 2020.0,
            "reward_risk": 2, "net_reward_risk": 1.9, "status": "OK", "lots": 0.01, "potential_loss": 10, "potential_profit": 19}
    a = {"timeframe": "H1", "score": 5, "htf": "H4", "htf_trend": "bullish", "bull_reasons": ["Trend: x"], "bear_reasons": []}
    checks = c.manual_checks("BUY", 2000.3, 2003.0, 1990.0, 2000.0, S)
    msg = format_signal("XAUUSD", a, plan, "BUY", None, checks)
    assert "Status: READY FOR MANUAL REVIEW" in msg and "check in MT5" in msg and "☐ MT5 Ask within 1 of 2000.30" in msg
    assert "not an instruction to enter" in msg
    blocked = format_signal("XAUUSD", a, {**plan, "status": NO_TRADE_RISK, "status_text": "too small",
                                           "min_lot_risk": 10, "risk_amount": 1}, "NO TRADE", None, checks)
    assert "Status: RISK LIMIT EXCEEDED" in blocked and "check in MT5" not in blocked


def test_weekly_loss_limit_blocks_with_plain_words():
    from goldbot.risk import NO_TRADE_WEEKLY
    r = ev(account_block=NO_TRADE_WEEKLY)
    assert r["status"] == c.RISK
    assert any(i["detail"] == "Account protection: weekly loss limit reached" for i in r["items"])
