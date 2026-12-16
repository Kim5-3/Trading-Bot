import json
from datetime import datetime, timedelta, timezone

import pytest

from goldbot import events as ev
from goldbot import protection as p
from goldbot import reminders as rem
from goldbot.config import Settings, load_settings, validate
from goldbot.risk import NO_TRADE_WEEKLY
from tests.test_engine import make, no_network  # noqa: F401  (fixture: no downloads)

WED = datetime(2026, 11, 25, 14, 3, tzinfo=timezone.utc)
MON = datetime(2026, 11, 23, 0, 0, tzinfo=timezone.utc)


def S(**kw):
    s = Settings(account_balance=10_000, **kw)
    validate(s)
    return s


def row(t, r):
    return {"outcome_time": t.isoformat(), "r_multiple": r}


# ---------------------------------------------------------------- account protection
def test_week_starts_monday_utc():
    assert p.week_start(WED) == MON
    assert p.week_start(MON) == MON


def test_losses_today_week_and_streak():
    rows = [row(MON - timedelta(days=1), -1.0),         # last week: not counted
            row(MON + timedelta(hours=5), -1.0),
            row(WED - timedelta(hours=3), 2.0),
            row(WED - timedelta(hours=2), -1.0),
            row(WED - timedelta(hours=1), -0.5)]
    lo = p.losses(rows, WED)
    assert lo == {"day_r": 1.5, "week_r": 2.5, "streak": 2, "streak_today": True}


def test_normal_and_caution():
    s = S(risk_percent=0.5, daily_max_loss_percent=2.0, weekly_max_loss_percent=5.0, max_consecutive_losses=4)
    ok = p.assess(s, {"day_r": 0, "week_r": 0, "streak": 0, "streak_today": False}, price=3000)
    assert ok["state"] == p.NORMAL and not ok["blocks_new_signals"]
    half_day = p.assess(s, {"day_r": 2, "week_r": 2, "streak": 2, "streak_today": True}, price=3000)
    assert half_day["state"] == p.CAUTION and "daily limit" in half_day["reason"]
    near_streak = p.assess(s, {"day_r": 0, "week_r": 0, "streak": 3, "streak_today": True}, price=3000)
    assert near_streak["state"] == p.CAUTION and "one more" in near_streak["reason"]


def test_limits_and_priority():
    s = S(risk_percent=0.5, daily_max_loss_percent=2.0, weekly_max_loss_percent=5.0, max_consecutive_losses=4)
    day = p.assess(s, {"day_r": 4, "week_r": 4, "streak": 1, "streak_today": True}, price=3000)
    assert day["state"] == p.DAILY and day["blocks_new_signals"]
    week = p.assess(s, {"day_r": 4, "week_r": 10, "streak": 1, "streak_today": True}, price=3000)
    assert week["state"] == p.WEEKLY and any("today" in x for x in week["other"])   # daily limit still listed
    off = p.assess(s, {"day_r": 4, "week_r": 10, "streak": 4, "streak_today": True}, price=3000)
    assert off["state"] == p.DISABLED
    old_streak = p.assess(s, {"day_r": 0, "week_r": 0, "streak": 4, "streak_today": False}, price=3000)
    assert old_streak["state"] == p.NORMAL                                           # pause ends the next day


def test_margin_warning_for_small_balance():
    s = Settings(account_balance=26, leverage=100, max_margin_fraction=0.5)
    res = p.assess(s, {"day_r": 0, "week_r": 0, "streak": 0, "streak_today": False}, price=3669.41)
    assert res["state"] == p.MARGIN and "demo" in res["reason"] and "26" not in res["reason"]  # balance not shown
    assert not res["blocks_new_signals"]
    assert p.assess(s, {"day_r": 0, "week_r": 0, "streak": 0, "streak_today": False})["state"] == p.NORMAL  # no price


def test_worse():
    assert p.worse(p.NORMAL, p.DAILY) and not p.worse(p.DAILY, p.NORMAL)
    assert p.worse(None, p.MARGIN) and not p.worse(None, p.NORMAL)


def test_weekly_limit_config():
    with pytest.raises(ValueError, match="weekly"):
        validate(Settings(daily_max_loss_percent=3.0, weekly_max_loss_percent=2.0))


def test_engine_weekly_block_protection_state_and_alerts(tmp_path):
    s, src, db, n, eng = make(tmp_path, account_balance=100_000)
    losses = [row(MON + timedelta(hours=10 + i), -1.0) for i in range(3)] + [row(MON + timedelta(hours=20), 1.0)]
    eng._closed_ok = lambda: losses * 4                 # 12 losses on Monday = 6% this week, 0 today
    risk_ev = ev.event_risk([], WED, 30, 30, 60)
    assert eng._account_block(WED, risk_ev) == NO_TRADE_WEEKLY
    eng.run_once(WED)
    st = json.loads((tmp_path / "data" / "status.json").read_text(encoding="utf-8"))
    assert st["protection"]["state"] == p.WEEKLY and st["account"]["block"] == NO_TRADE_WEEKLY
    eng.run_once(WED + timedelta(minutes=15))
    assert len([m for m in n.sent if "Account protection" in m]) == 1          # alerted once, not every run
    eng._closed_ok = lambda: []
    eng.run_once(WED + timedelta(minutes=30))
    msgs = [m for m in n.sent if "Account protection" in m]
    assert len(msgs) == 2 and "WEEKLY LOSS LIMIT → NORMAL" in msgs[-1] and "✅" in msgs[-1]


def test_engine_normal_start_is_silent(tmp_path):
    s, src, db, n, eng = make(tmp_path, account_balance=100_000)
    eng.run_once(WED)
    st = json.loads((tmp_path / "data" / "status.json").read_text(encoding="utf-8"))
    assert st["protection"]["state"] == p.NORMAL
    assert not [m for m in n.sent if "Account protection" in m]


# ---------------------------------------------------------------- news calendar coverage
def E(day, name, src="events.yaml"):
    return ev.Event(f"{day}T13:30:00+00:00", name, "high", src)


def test_categories():
    assert ev.category_of("CPI inflation report (BLS)") == "CPI"
    assert ev.category_of("CPI (US inflation)") == "CPI"
    assert ev.category_of("Nonfarm Payrolls / jobs report (BLS)") == "Jobs"
    assert ev.category_of("PPI producer prices (BLS)") == "PPI"
    assert ev.category_of("PCE inflation / personal income (BEA)") == "PCE"
    assert ev.category_of("FOMC rate decision") == "FOMC"
    assert ev.category_of("JOLTS job openings") is None


def test_coverage_states():
    now = datetime(2027, 11, 20, tzinfo=timezone.utc)
    events = [E("2027-12-10", "CPI inflation report (BLS)"), E("2028-03-01", "CPI inflation report (BLS)"),
              E("2027-12-03", "Nonfarm Payrolls / jobs report (BLS)"),
              E("2027-11-01", "PPI producer prices (BLS)"),
              E("2028-01-26", "FOMC rate decision", "federalreserve.gov")]
    cov = {c["category"]: c for c in ev.coverage(events, now)}
    assert cov["CPI"]["state"] == "ok" and cov["CPI"]["last"].startswith("2028-03-01")
    assert cov["Jobs"]["state"] == "warn" and cov["Jobs"]["days_left"] == 13
    assert cov["PPI"]["state"] == "fail"                                   # last date already passed
    assert cov["PCE"]["state"] == "fail" and cov["PCE"]["last"] is None    # no dates at all
    assert cov["FOMC"]["source"] == "federalreserve.gov" and cov["FOMC"]["official"].startswith("https://")


def test_real_events_file_covers_all_typed_categories():
    cov = {c["category"]: c for c in ev.coverage(ev.load_manual(ev.Path("events.yaml")), datetime(2026, 12, 16, tzinfo=timezone.utc))}
    for cat in ("CPI", "Jobs", "PPI", "PCE"):
        assert cov[cat]["state"] == "ok", cat


def test_engine_publishes_coverage_and_reminds_once(tmp_path):
    s, src, db, n, eng = make(tmp_path, account_balance=100_000)
    (tmp_path / "events.yaml").write_text('- time: "2026-12-10 13:30"\n  name: "CPI inflation report (BLS)"\n'
                                          '  impact: high\n- time: "2026-11-27 13:30"\n  name: "PPI producer prices (BLS)"\n'
                                          '  impact: medium\n', encoding="utf-8")
    eng.run_once(WED)
    eng.run_once(WED + timedelta(minutes=15))
    st = json.loads((tmp_path / "data" / "status.json").read_text(encoding="utf-8"))
    cov = {c["category"]: c for c in st["events"]["coverage"]}
    assert cov["CPI"]["state"] == "warn" and cov["CPI"]["days_left"] == 14
    cpi = [m for m in n.sent if "CPI inflation dates run out on 2026-12-10" in m]
    assert len(cpi) == 1 and "events.yaml" in cpi[0] and "bls.gov" in cpi[0]
    assert len([m for m in n.sent if "no future PCE inflation dates" in m]) == 1
    assert st["events"]["upcoming"][0]["category"] == "PPI"


def test_no_reminders_when_switched_off(tmp_path):
    s, src, db, n, eng = make(tmp_path, account_balance=100_000, notify_reminders=False,
                              expiry_reminders=[{"name": "Plan", "date": "2026-11-26"}])
    eng.run_once(WED)
    assert not [m for m in n.sent if "📅" in m or "⏰" in m]


# ---------------------------------------------------------------- expiry reminders
def test_reminder_steps():
    assert rem.step(45) is None
    assert rem.step(30) == "30" and rem.step(8) == "30"
    assert rem.step(7) == "7" and rem.step(2) == "7"
    assert rem.step(1) == "1" and rem.step(0) == "1"
    assert rem.step(-1) == "expired"


def test_reminder_status_and_message():
    now = datetime(2026, 12, 16, 9, tzinfo=timezone.utc)
    items = rem.status([{"name": "GitHub token", "date": "2027-12-06", "note": "Make a new one"},
                        {"name": "iTick plan", "date": "2026-12-14"}], now)
    assert [i["name"] for i in items] == ["iTick plan", "GitHub token"]       # most urgent first
    assert items[0]["state"] == "fail" and items[0]["days_left"] == -2
    assert items[1]["state"] == "ok" and items[1]["days_left"] == 355
    assert "has run out" in rem.message(items[0])
    soon = rem.status([{"name": "X", "date": "2026-12-17", "note": "Renew"}], now)[0]
    assert soon["state"] == "warn" and rem.message(soon) == "⏰ X runs out tomorrow (2026-12-17).\nRenew"


def test_engine_reminders_30_7_1_expired_once_each(tmp_path):
    s, src, db, n, eng = make(tmp_path, account_balance=100_000,
                              expiry_reminders=[{"name": "Plan", "date": "2027-01-10", "note": "Renew"}])
    start = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)   # 40 days before
    for d in range(0, 45):
        for h in (0, 6):                                     # two runs a day
            t = start + timedelta(days=d, hours=h)
            src.now = t
            eng.run_once(t)
    sent = [m for m in n.sent if m.startswith("⏰ Plan")]
    assert [m.split(" (")[0] for m in sent] == ["⏰ Plan runs out in 30 days", "⏰ Plan runs out in 7 days",
                                               "⏰ Plan runs out tomorrow", "⏰ Plan has run out"]
    st = json.loads((tmp_path / "data" / "status.json").read_text(encoding="utf-8"))
    assert st["reminders"][0]["name"] == "Plan" and st["reminders"][0]["state"] == "fail"


def test_reminder_config_validation():
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        validate(Settings(expiry_reminders=[{"name": "X", "date": "next year"}]))
    with pytest.raises(ValueError, match="name"):
        validate(Settings(expiry_reminders=[{"date": "2027-01-01"}]))
    assert load_settings().expiry_reminders                   # the real config has reminders
