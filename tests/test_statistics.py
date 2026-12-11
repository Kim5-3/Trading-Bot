import pytest

from goldbot.performance import stats
from goldbot.statistics import (INCONCLUSIVE, INSUFFICIENT, NEGATIVE, PROMISING, SUPPORTED, bh_qvalues,
                                block_bootstrap_ci, by_year, monte_carlo, ratios, robustness, verdict)


def rows(rs, year="2025"):
    return [{"time": f"{year}-01-{1 + i % 28:02d}T00:00:00+00:00", "outcome": "WIN" if x > 0 else "LOSS",
             "r_multiple": x} for i, x in enumerate(rs)]


def test_bootstrap_is_deterministic_and_brackets_mean():
    rs = [2.0, -1.0, -1.0, 2.0, -1.0, 2.0, -1.0, -1.0, 2.0, -1.0] * 6
    a, b = block_bootstrap_ci(rs), block_bootstrap_ci(rs)
    assert a == b
    mean = sum(rs) / len(rs)
    assert a[0] < mean < a[1]
    assert block_bootstrap_ci([1.0]) is None


def test_monte_carlo_drawdown_and_streak():
    mc = monte_carlo([-1.0] * 10)
    assert mc["max_drawdown_r"]["median"] == 10 and mc["losing_streak"]["p95"] == 10
    assert mc["chance_negative_pct"] == 100
    good = monte_carlo([2.0, -1.0] * 20, horizon=50)
    assert good["trades"] == 50 and good["chance_negative_pct"] < 10
    assert good["max_drawdown_r"]["median"] <= good["max_drawdown_r"]["p95"]


def test_benjamini_hochberg():
    # textbook example: p = 0.01, 0.04, 0.03, 0.005 -> q = 0.02, 0.04, 0.04, 0.02
    assert bh_qvalues([0.01, 0.04, 0.03, 0.005]) == [0.02, 0.04, 0.04, 0.02]
    assert bh_qvalues([None, 0.5]) == [None, 0.5]
    assert bh_qvalues([]) == []


def test_verdict_categories():
    assert verdict(10, (0.5, 1.0))[0] == INSUFFICIENT
    assert verdict(50, (-0.5, -0.1))[0] == NEGATIVE
    assert verdict(50, (-0.1, 0.4))[0] == INCONCLUSIVE
    assert verdict(50, (0.1, 0.4))[0] == PROMISING            # too few trades
    assert verdict(150, (0.1, 0.4), q=0.2)[0] == PROMISING    # fails multiple-testing correction
    assert verdict(150, (0.1, 0.4), q=0.01)[0] == SUPPORTED
    assert verdict(150, (0.1, 0.4))[0] == SUPPORTED


def test_ratios_and_by_year():
    r = ratios([2.0, -1.0, 2.0, -1.0])
    assert r["recovery_factor"] == 2.0 and r["sharpe_per_trade"] > 0 and r["sortino_per_trade"] == pytest.approx(0.707, abs=0.01)
    y = by_year(rows([2.0, -1.0], "2024") + rows([-1.0], "2025"))
    assert y["2024"]["total_r"] == 1.0 and y["2025"]["expectancy_r"] == -1.0
    live = [{"candle_time": "2026-12-09T10:00:00+00:00", "outcome": "LOSS", "r_multiple": -1.0}]
    assert by_year(live) == {"2026": {"closed": 1, "total_r": -1.0, "expectancy_r": -1.0, "win_rate": 0.0}}


def test_robustness_and_stats_verdict():
    rb = robustness(rows([2.0, -1.0, -1.0] * 40))       # +0.0R per trade, 120 trades
    assert rb["closed"] == 120 and rb["verdict"] == INCONCLUSIVE and rb["monte_carlo"]["trades"] == 100
    assert robustness([])["verdict"] == INSUFFICIENT
    st = stats(rows([-1.0] * 40))
    assert st["verdict"] == NEGATIVE
    st = stats(rows([-1.0, -1.0, -1.0, 2.0] * 10))
    assert st["verdict"] == INCONCLUSIVE and "recovery_factor" in st
