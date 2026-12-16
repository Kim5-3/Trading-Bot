import numpy as np

from goldbot.signals import Analysis
from goldbot.votes import VOTES, drop_one_setup, matrix, overlap, vote_vector

ALL_BUY = ["Trend: price > EMA20 > EMA50 > EMA200", "Higher timeframe (H4) bullish", "Momentum: MACD rising above signal, RSI 60",
           "Structure: BOS up", "Location: breakout", "Trigger: Bullish engulfing"]


def an(bull, bear=(), direction="BUY"):
    return Analysis(timeframe="H1", candle_time="2025-01-06T10:00:00+00:00", close=2000, action="WAIT", grade="none",
                    score=max(len(bull), len(bear)), direction=direction, bull_score=len(bull), bear_score=len(bear),
                    bull_reasons=list(bull), bear_reasons=list(bear), stop_anchor=1990.0)


def test_vote_vector_reads_reason_prefixes():
    vv = vote_vector(an(ALL_BUY[:2] + ALL_BUY[5:]), "BUY")
    assert vv == {"trend": True, "higher_tf": True, "momentum": False, "structure": False, "location": False, "trigger": True}
    assert not any(vote_vector(an(ALL_BUY), "SELL").values())


def test_overlap_identical_votes_count_once():
    # trend and higher_tf always together, the others independent coin flips
    rng = np.random.default_rng(0)
    rows = []
    for _ in range(2000):
        tr = rng.random() < 0.5
        rows.append([tr, tr] + list(rng.random(4) < 0.5))
    ov = overlap(np.array(rows, dtype=float))
    assert ov["correlation"]["trend"]["higher_tf"] == 1.0
    assert ov["strongest_pairs"][0]["a"] == "trend" and ov["strongest_pairs"][0]["b"] == "higher_tf"
    assert 4.3 < ov["effective_independent_votes"] < 4.7      # one duplicated pair: eigenvalues 2,1,1,1,1,0 -> 4.5
    assert ov["p_b_given_a"]["trend"]["higher_tf"] == 1.0


def test_independent_votes_give_about_six():
    rng = np.random.default_rng(1)
    ov = overlap((rng.random((5000, 6)) < 0.4).astype(float))
    assert ov["effective_independent_votes"] > 5.7


def test_matrix_skips_sides_without_votes():
    m = matrix([an(ALL_BUY[:3]), an([], [])])
    assert m.shape == (1, len(VOTES)) and m[0].tolist() == [1, 1, 1, 0, 0, 0]


def test_drop_one_setup():
    five = ALL_BUY[:5]                                   # no trigger
    assert drop_one_setup(None, 5)(an(five), None) == ("BUY", 1990.0)
    assert drop_one_setup("trend", 4)(an(five), None) == ("BUY", 1990.0)      # 4 of the other 5
    assert drop_one_setup("trend", 4)(an(ALL_BUY[:4]), None) is None           # only 3 without trend
    assert drop_one_setup(None, 5)(an(ALL_BUY[:4]), None) is None
