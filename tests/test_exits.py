"""Exit models: conservative intrabar order, break-even, partial targets, trailing, costs."""
from datetime import timedelta

import pytest

from goldbot.exits import MODELS, simulate_exit
from goldbot.risk import net_r
from tests.helpers import T0, candles

COST = dict(spread=0.0, slippage=0.0, commission_per_lot=0.0, tick_size=0.01, tick_value=1.0)


def run(rows, model, direction="BUY", entry=100.0, sl=98.0, tp_r=2.0, atr=2.0, expiry_bars=48, **cost):
    c = {**COST, **cost}
    return simulate_exit(direction, entry, sl, tp_r, MODELS[model], candles(rows, minutes=5), 5,
                         T0 + timedelta(minutes=5 * expiry_bars), c["spread"], c["slippage"],
                         c["commission_per_lot"], c["tick_size"], c["tick_value"], atr, T0)


def test_fixed_win_loss_and_same_candle_is_loss():
    assert run([(100, 104.5, 99.5, 104)], "fixed").r_multiple == pytest.approx(2.0)
    assert run([(100, 101, 97.5, 98)], "fixed").r_multiple == pytest.approx(-1.0)
    both = run([(100, 105, 97, 100)], "fixed")
    assert both.outcome == "LOSS" and both.r_multiple == pytest.approx(-1.0)


def test_fixed_matches_net_r_with_costs():
    res = run([(100, 104.5, 99.5, 104)], "fixed", slippage=0.1, commission_per_lot=3.0)
    ref = net_r("BUY", 100.0, 104.0, "tp", 2.0, 0.1, 3.0, 0.01, 1.0)
    assert res.r_multiple == pytest.approx(ref, abs=1e-3)
    res = run([(100, 100.5, 97.9, 98)], "fixed", slippage=0.1, commission_per_lot=3.0)
    assert res.r_multiple == pytest.approx(-1.0, abs=1e-3)


def test_breakeven_applies_from_next_candle_only():
    # +1R touched, then back through entry: break-even saves the loss
    assert run([(100, 102.2, 99.5, 101), (101, 101, 99.0, 99.5)], "breakeven").r_multiple == pytest.approx(0.0)
    # +1R and the original stop in the SAME candle: still a full loss
    assert run([(100, 102.2, 97.5, 99)], "breakeven").r_multiple == pytest.approx(-1.0)


def test_partial_targets():
    # TP1 (1R) then stopped at break-even: 1/3 x 1R
    res = run([(100, 102.1, 99.5, 101), (101, 101.5, 99.5, 100)], "partial")
    assert res.r_multiple == pytest.approx(1 / 3, abs=1e-3)
    # all three targets: (1+2+3)/3 = 2R
    res = run([(100, 102.1, 99.5, 102), (102, 106.5, 101.5, 106)], "partial")
    assert res.outcome == "WIN" and res.r_multiple == pytest.approx(2.0, abs=1e-3)


def test_trailing_stop_locks_profit():
    # best 106 (+3R) -> trail at 106 - 1.5*2 = 103 -> exit at 103 = +1.5R
    res = run([(100, 102.5, 99.5, 102), (102, 106, 101.5, 105), (105, 105, 102.5, 103)], "trail")
    assert res.r_multiple == pytest.approx(1.5, abs=1e-3)


def test_sell_uses_ask_and_expiry_is_market_exit():
    # SELL entry 100 (bid), spread 0.5: target 96 needs ASK <= 96 -> bid low <= 95.5
    assert run([(100, 100.4, 95.6, 96)], "fixed", direction="SELL", sl=102.0, spread=0.5).outcome == "OPEN"  # ask 96.1
    res = run([(100, 100.4, 95.6, 96)] * 3, "fixed", direction="SELL", sl=102.0, spread=0.5, expiry_bars=3)
    assert res.outcome == "EXPIRED" and res.r_multiple == pytest.approx((100 - 96.5) / 2, abs=1e-3)
    res = run([(100, 100.4, 95.4, 96)], "fixed", direction="SELL", sl=102.0, spread=0.5)
    assert res.outcome == "WIN"


def test_gap_through_stop_fills_at_the_open():
    # BUY entry 100, stop 98. Second candle opens at 95 (gap) -> exit at 95 = -2.5R, not -1R.
    r = run([(100, 100.5, 99.5, 100), (95, 96, 94, 95.5)], "fixed")
    assert r.outcome == "LOSS" and r.r_multiple == pytest.approx(-2.5)
    # SELL entry 100, stop 102. Gap up to 104 -> -2R.
    s = run([(100, 100.5, 99.5, 100), (104, 105, 103, 104)], "fixed", direction="SELL", sl=102.0)
    assert s.r_multiple == pytest.approx(-2.0)
    # No gap: an ordinary stop touch is still exactly -1R.
    assert run([(100, 100.5, 97.5, 98)], "fixed").r_multiple == pytest.approx(-1.0)


def test_live_evaluator_gap_exit_price():
    from goldbot.evaluator import evaluate
    rows = candles([(100, 100.5, 99.5, 100), (95, 96, 94, 95.5)], minutes=5)
    out = evaluate("BUY", 98.0, 104.0, 0.0, rows, 5, T0, T0 + timedelta(hours=4), T0 + timedelta(hours=1))
    assert out.outcome == "LOSS" and out.exit_price == 95.0
    assert net_r("BUY", 100.0, out.exit_price, "sl", 2.0, 0.0, 0.0, 0.01, 1.0) == pytest.approx(-2.5)
    out = evaluate("SELL", 102.0, 96.0, 0.25, candles([(100, 100.5, 99.5, 100), (104, 105, 103, 104)], minutes=5),
                   5, T0, T0 + timedelta(hours=4), T0 + timedelta(hours=1))
    assert out.exit_price == pytest.approx(104.25)       # ask = bid open + spread


def test_cost_stress_multiplier_lowers_results():
    from goldbot.backtest import precompute, simulate
    from goldbot.datasource import DemoSource
    from tests.helpers import settings
    from tests.test_engine import WED
    s = settings()
    src = DemoSource(s)
    src.now = WED
    df = src.candles("M15", 900).iloc[:-1]
    ind, bars = precompute(df, "M15", None)
    ov = {"min_score": 3, "require_htf_agreement": False}
    base = {r["time"]: r["r_multiple"] for r in simulate(ind, bars, "M15", s, src.symbol_spec(), None, ov)}
    dear = {r["time"]: r["r_multiple"] for r in simulate(ind, bars, "M15", s, src.symbol_spec(), None,
                                                          {**ov, "_cost_mult": 3.0})}
    common = set(base) & set(dear)
    assert common, "need trades to compare"
    assert sum(dear[t] for t in common) < sum(base[t] for t in common)
    assert s.slippage == 0.10                     # the caller's settings are not modified
