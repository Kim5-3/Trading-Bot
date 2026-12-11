from datetime import timedelta

import pytest

from goldbot.config import Settings, validate
from goldbot.datasource import SymbolSpec
from goldbot.evaluator import evaluate
from goldbot.events import Event, event_risk, parse_bls_ics, parse_fomc
from goldbot.performance import stats, wilson
from goldbot.risk import (INVALID, NO_TRADE_EVENT, NO_TRADE_MARGIN, NO_TRADE_RISK, NO_TRADE_SPREAD, OK, net_r,
                          plan_trade)
from tests.helpers import T0, candles, settings

SPEC = SymbolSpec(name="XAU/USD", digits=2, point=0.01, tick_size=0.01, tick_value=1.0, contract_size=100,
                  volume_min=0.01, volume_max=100, volume_step=0.01, stops_level=0, spread_points=25)


def plan(direction="BUY", balance=26.0, atr_v=4.0, bid=4000.0, ask=4000.25, anchor=None, block=None, **kw):
    s = settings(slippage=0.0, commission_per_lot=0.0, **kw)
    return plan_trade(direction, bid, ask, atr_v, SPEC, s, balance, anchor, block)


# ---------------------------------------------------------------- risk
def test_26_dollar_account_is_no_trade():
    p = plan()
    assert p.status == NO_TRADE_RISK and p.lots == 0 and p.risk_amount == 0.13
    assert p.min_lot_risk == pytest.approx(6.0)
    assert p.status_text == "NO TRADE – RISK LIMIT EXCEEDED"


def test_min_lot_margin_on_26_dollars_matches_mt5():
    # MT5 order_calc_margin on MetaQuotes-Demo gave $36.55 for 0.01 lot at ~3655 and 1:100
    p = plan(bid=3655.0, ask=3655.25)
    assert p.min_lot_margin == pytest.approx(36.55, abs=0.05)


def test_atr_stop_levels_and_sizing():
    p = plan(balance=10000)
    assert p.sl_basis == "ATR" and p.entry == 4000.25 and p.sl == pytest.approx(3994.25) and p.tp == pytest.approx(4012.25)
    assert p.status == OK and p.lots == 0.08 and p.potential_loss <= p.risk_amount


def test_structure_stop_and_clamping():
    p = plan(balance=10000, anchor=3993.0)          # 7.25 + buffer: within 1..3 ATR
    assert p.sl_basis == "structure" and p.sl < 3993.0
    near = plan(balance=10000, anchor=3999.5)       # too close: widened to 1 ATR, never tighter
    assert near.sl_distance >= 4.0 - 0.01
    far = plan(balance=10000, anchor=3960.0)        # > 3 ATR: falls back to ATR stop
    assert far.sl_basis == "ATR"


def test_costs_reduce_net_reward():
    s = settings(slippage=0.10, commission_per_lot=7.0)
    p = plan_trade("BUY", 4000, 4000.25, 4.0, SPEC, s, 10000)
    assert p.net_reward_risk < p.reward_risk
    assert p.potential_loss <= p.risk_amount


def test_blocks_spread_margin_invalid():
    assert plan(balance=10000, ask=4002.0).status == NO_TRADE_SPREAD
    assert plan(balance=10000, block=NO_TRADE_EVENT).status == NO_TRADE_EVENT
    assert plan(balance=10000, atr_v=float("nan")).status == INVALID
    assert plan(balance=300, risk_percent=5.0, max_margin_fraction=0.1).status == NO_TRADE_MARGIN


def test_never_exceeds_risk_randomised():
    import numpy as np
    rng = np.random.default_rng(3)
    for _ in range(400):
        s = settings(risk_percent=float(rng.uniform(0.1, 3)), slippage=float(rng.uniform(0, 0.5)),
                     commission_per_lot=float(rng.uniform(0, 10)), max_margin_fraction=1.0)
        p = plan_trade("SELL", 4000, 4000.3, float(rng.uniform(0.5, 30)), SPEC, s, float(rng.uniform(20, 50000)))
        if p.status == OK:
            assert p.potential_loss <= p.risk_amount + 1e-9


def test_net_r():
    assert net_r("BUY", 100, 110, "tp", 5, 0, 0, 0.01, 1.0) == pytest.approx(2.0)
    assert net_r("BUY", 100, 95, "sl", 5, 0, 0, 0.01, 1.0) == pytest.approx(-1.0)
    assert net_r("BUY", 100, 95, "sl", 5, 0.5, 0, 0.01, 1.0) == pytest.approx(-1.0)  # loss incl. slippage = 1R
    assert net_r("BUY", 100, 110, "tp", 5, 0.5, 0, 0.01, 1.0) < 2.0


# ---------------------------------------------------------------- evaluator
END = T0 + timedelta(days=10)


def test_same_candle_sl_and_tp_is_loss():
    assert evaluate("BUY", 95, 110, 0, candles([(100, 112, 94, 101)]), 15, T0, END, END).outcome == "LOSS"


def test_candles_before_entry_are_ignored():
    df = candles([(100, 100.5, 90, 100), (100, 111, 99, 110)])   # first candle would hit SL
    out = evaluate("BUY", 95, 110, 0, df, 15, T0 + timedelta(minutes=15), END, END)
    assert out.outcome == "WIN"


def test_sell_stop_uses_ask():
    assert evaluate("SELL", 105, 90, 0.3, candles([(100, 104.8, 99, 100)]), 15, T0, END, END).outcome == "LOSS"


def test_expiry_only_on_closed_candles():
    df = candles([(100, 102, 99, 101)] * 3)
    exp = T0 + timedelta(minutes=45)
    assert evaluate("BUY", 95, 110, 0, df, 15, T0, exp, T0 + timedelta(minutes=40)).outcome == "OPEN"
    out = evaluate("BUY", 95, 110, 0, df, 15, T0, exp, T0 + timedelta(minutes=46))
    assert out.outcome == "EXPIRED" and out.exit_kind == "market"


# ---------------------------------------------------------------- statistics
def test_stats_metrics():
    rows = [{"outcome": "WIN", "r_multiple": 2.0}, {"outcome": "LOSS", "r_multiple": -1.0},
            {"outcome": "LOSS", "r_multiple": -1.0}, {"outcome": "WIN", "r_multiple": 2.0},
            {"outcome": "OPEN", "r_multiple": None}]
    st = stats(rows)
    assert st["closed"] == 4 and st["open"] == 1 and st["win_rate"] == 50.0
    assert st["profit_factor"] == 2.0 and st["expectancy_r"] == 0.5
    assert st["max_consecutive_losses"] == 2 and st["max_drawdown_r"] == 2.0
    lo, hi = wilson(50, 100)
    assert 39 < lo < 41 and 59 < hi < 61


# ---------------------------------------------------------------- events
FOMC_HTML = """<h4><a id="1">2026 FOMC Meetings</a></h4></div>
<div class="row fomc-meeting" "><div class="fomc-meeting__month col-xs-5"><strong>January</strong></div>
 <div class="fomc-meeting__date col-xs-4">27-28</div></div>
<div class="row fomc-meeting" "><div class="fomc-meeting__month col-xs-5"><strong>July</strong></div>
 <div class="fomc-meeting__date col-xs-4">28-29</div></div>
<div class="row fomc-meeting" "><div class="fomc-meeting__month col-xs-5"><strong>Apr/May</strong></div>
 <div class="fomc-meeting__date col-xs-4">30-1</div></div>
<div class="row fomc-meeting" "><div class="fomc-meeting__month col-xs-5"><strong>August</strong></div>
 <div class="fomc-meeting__date col-xs-4">22 (notation vote)</div></div>"""


def test_parse_fomc_converts_2pm_new_york_to_utc():
    ev = parse_fomc(FOMC_HTML)
    times = [e.time for e in ev]
    assert "2026-01-28T19:00:00+00:00" in times      # winter: 14:00 EST = 19:00 UTC
    assert "2026-07-29T18:00:00+00:00" in times      # summer: 14:00 EDT = 18:00 UTC
    assert "2026-05-01T18:00:00+00:00" in times      # Apr/May meeting ends in May
    assert len(ev) == 3                              # notation vote skipped


def test_parse_bls_ics():
    ics = ("BEGIN:VEVENT\nDTSTART;TZID=US-Eastern:20261204T083000\nSUMMARY:Employment Situation for November 2026\nEND:VEVENT\n"
           "BEGIN:VEVENT\nDTSTART;TZID=US-Eastern:20261210T083000\nSUMMARY:Consumer Price Index for November 2026\nEND:VEVENT\n"
           "BEGIN:VEVENT\nDTSTART;TZID=US-Eastern:20261211T100000\nSUMMARY:Something else\nEND:VEVENT\n")
    ev = parse_bls_ics(ics)
    assert [e.name for e in ev] == ["Nonfarm Payrolls / jobs report", "CPI (US inflation)"]
    assert ev[0].time == "2026-12-04T13:30:00+00:00"


def test_event_window():
    e = Event((T0 + timedelta(hours=2)).isoformat(), "FOMC rate decision", "high", "test")
    assert event_risk([e], T0, 30, 30, 60).blocking is None
    assert event_risk([e], T0 + timedelta(minutes=95), 30, 30, 60).blocking is e
    assert event_risk([e], T0 + timedelta(minutes=145), 30, 30, 60).blocking is e
    assert event_risk([e], T0 + timedelta(minutes=151), 30, 30, 60).blocking is None
    assert event_risk([e], T0 + timedelta(minutes=70), 30, 30, 60).warning is e


# ---------------------------------------------------------------- config
def test_config_validation():
    validate(Settings())
    with pytest.raises(ValueError):
        validate(Settings(risk_percent=50))
    with pytest.raises(ValueError):
        validate(Settings(timeframes=["M15"], primary_timeframe="H1"))
    with pytest.raises(ValueError):
        validate(Settings(timeframes=["D1"], primary_timeframe="D1"))
    with pytest.raises(ValueError):
        validate(Settings(sessions=["Tokyo"]))
    with pytest.raises(ValueError):
        validate(Settings(sessions=[]))


# ---------------------------------------------------------------- weekend / rollover timing
def test_time_block_weekend_and_rollover():
    from datetime import datetime, timezone
    from goldbot.risk import NO_TRADE_ROLLOVER, NO_TRADE_WEEKEND, time_block
    s = Settings()                     # 120 min before Friday close, 30 min around the daily break
    u = lambda *a: datetime(*a, tzinfo=timezone.utc)
    # winter (EST = UTC-5): Friday close 22:00 UTC
    assert time_block(u(2026, 12, 11, 19, 59), s) is None              # Fri 14:59 NY
    assert time_block(u(2026, 12, 11, 20, 0), s) == NO_TRADE_WEEKEND   # Fri 15:00 NY
    assert time_block(u(2026, 12, 11, 21, 59), s) == NO_TRADE_WEEKEND
    # daily break 17:00-18:00 NY: blocked 16:30-17:00 and 18:00-18:30
    assert time_block(u(2026, 12, 9, 21, 29), s) is None               # Wed 16:29 NY
    assert time_block(u(2026, 12, 9, 21, 30), s) == NO_TRADE_ROLLOVER  # Wed 16:30 NY
    assert time_block(u(2026, 12, 9, 23, 15), s) == NO_TRADE_ROLLOVER  # Wed 18:15 NY
    assert time_block(u(2026, 12, 9, 23, 30), s) is None               # Wed 18:30 NY
    assert time_block(u(2026, 12, 6, 23, 10), s) == NO_TRADE_ROLLOVER  # Sunday reopen
    # summer (EDT = UTC-4): same New York times, one hour earlier in UTC
    assert time_block(u(2026, 7, 22, 20, 45), s) == NO_TRADE_ROLLOVER  # Wed 16:45 NY
    # switched off
    off = Settings(weekend_block_minutes=0, rollover_block_minutes=0)
    assert time_block(u(2026, 12, 11, 21, 0), off) is None


# ---------------------------------------------------------------- still OK to enter?
def test_entry_limit_on_plan():
    p = plan(balance=100000.0)
    assert p.status == OK
    assert p.entry_limit == pytest.approx(p.entry + 0.3 * p.sl_distance, abs=0.011)
    s = plan(direction="SELL", balance=100000.0)
    assert s.entry_limit == pytest.approx(s.entry - 0.3 * s.sl_distance, abs=0.011)


def test_entry_check_cases():
    from goldbot.risk import entry_check
    # BUY entry 2000, SL 1990, TP 2020; limit = 2003 with 0.3 R
    ok = entry_check("BUY", 2000, 1990, 2020, 2001.0, 2001.2, 0.3)
    assert ok["ok"] and ok["entry_limit"] == 2003 and "2003.00" in ok["verdict"]
    late = entry_check("BUY", 2000, 1990, 2020, 2005.0, 2005.2, 0.3)
    assert not late["ok"] and "Too late" in late["verdict"] and late["moved_r"] == pytest.approx(0.52)
    assert late["rr_now"] == pytest.approx(14.8 / 15.2, abs=0.01)
    near_sl = entry_check("BUY", 2000, 1990, 2020, 1994.0, 1994.2, 0.3)
    assert not near_sl["ok"] and "half-way" in near_sl["verdict"]
    assert "stop loss" in entry_check("BUY", 2000, 1990, 2020, 1989.0, 1989.2, 0.3)["verdict"]
    assert "take profit" in entry_check("BUY", 2000, 1990, 2020, 2021.0, 2021.2, 0.3)["verdict"]
    # SELL uses the bid; limit below the entry
    sell = entry_check("SELL", 2000, 2010, 1980, 1996.0, 1996.3, 0.3)
    assert sell["entry_limit"] == 1997 and not sell["ok"] and "below" in sell["verdict"]
    assert entry_check("SELL", 2000, 2010, 1980, 1998.5, 1998.8, 0.3)["ok"]


def test_repository_config_yaml_loads():
    from goldbot.config import load_settings
    s = load_settings()           # the real config.yaml must always validate, or the live bot stops
    assert s.track_setups and s.timeframes
