"""The six votes as data, for research: which votes a setup had, how often votes appear together and
how many INDEPENDENT pieces of evidence the six votes really are.

If two votes almost always appear together (e.g. the EMA trend and the higher-timeframe trend), "5 of 6"
is weaker evidence than it sounds, because those two count the same thing twice.
"""
from __future__ import annotations

import numpy as np

VOTES = ("trend", "higher_tf", "momentum", "structure", "location", "trigger")
PREFIX = {"trend": "Trend:", "higher_tf": "Higher timeframe", "momentum": "Momentum:",
          "structure": "Structure:", "location": "Location:", "trigger": "Trigger:"}
NAMES = {"trend": "EMA trend", "higher_tf": "Higher timeframe", "momentum": "Momentum (MACD + RSI)",
         "structure": "Structure (BOS/CHoCH/chart pattern)", "location": "Location (breakout/retest/bounce/sweep)",
         "trigger": "Trigger candle"}


def vote_vector(a, direction: str) -> dict:
    """{vote: True/False} for one side of an Analysis."""
    reasons = a.bull_reasons if direction == "BUY" else a.bear_reasons
    return {v: any(r.startswith(PREFIX[v]) for r in reasons) for v in VOTES}


def matrix(analyses) -> np.ndarray:
    """One row per (candle, side) with at least one vote; columns = VOTES (0/1)."""
    rows = []
    for a in analyses:
        for d in ("BUY", "SELL"):
            vv = vote_vector(a, d)
            if any(vv.values()):
                rows.append([int(vv[v]) for v in VOTES])
    return np.array(rows, dtype=float).reshape(-1, len(VOTES))


def overlap(m: np.ndarray) -> dict:
    """Frequency, pairwise correlation (phi), P(B | A) and the effective number of independent votes
    (participation ratio of the correlation matrix eigenvalues: 6 = fully independent, 1 = all the same;
    one fully duplicated pair among six gives 4.5)."""
    n = len(m)
    if n < 2:
        return {"rows": n}
    freq = m.mean(axis=0)
    sd = m.std(axis=0)
    ok = sd > 0
    corr = np.full((len(VOTES), len(VOTES)), np.nan)
    if ok.sum() >= 2:
        c = np.corrcoef(m[:, ok].T)
        idx = np.where(ok)[0]
        for a_, i in enumerate(idx):
            for b_, j in enumerate(idx):
                corr[i, j] = c[a_, b_]
    cond = {}
    for i, a in enumerate(VOTES):
        has = m[:, i] == 1
        cond[a] = {b: (round(float(m[has, j].mean()), 3) if has.any() else None) for j, b in enumerate(VOTES) if b != a}
    sub = corr[np.ix_(ok, ok)]
    eig = np.clip(np.linalg.eigvalsh(sub), 0, None) if ok.sum() >= 2 else np.array([1.0])
    n_eff = float(eig.sum() ** 2 / (eig ** 2).sum()) if (eig ** 2).sum() > 0 else None
    pairs = sorted(((VOTES[i], VOTES[j], float(corr[i, j])) for i in range(len(VOTES)) for j in range(i + 1, len(VOTES))
                    if not np.isnan(corr[i, j])), key=lambda x: -abs(x[2]))
    return {"rows": n,
            "frequency": {v: round(float(f), 3) for v, f in zip(VOTES, freq)},
            "correlation": {a: {b: (None if np.isnan(corr[i, j]) else round(float(corr[i, j]), 3))
                                for j, b in enumerate(VOTES)} for i, a in enumerate(VOTES)},
            "p_b_given_a": cond,
            "strongest_pairs": [{"a": a, "b": b, "phi": round(c, 3)} for a, b, c in pairs[:5]],
            "effective_independent_votes": None if n_eff is None else round(n_eff, 2)}


def drop_one_setup(drop: str | None, need: int):
    """Setup function for backtest.simulate: the analysis' better side, counting every vote except `drop`,
    needs >= need votes. drop=None reproduces the live score rule."""
    def fn(a, _ctx):
        best = None
        for d in ("BUY", "SELL"):
            vv = vote_vector(a, d)
            score = sum(v for k, v in vv.items() if k != drop)
            if score >= need and (best is None or score > best[1]):
                best = (d, score)
        if best is None or a.direction != best[0]:
            return None
        return best[0], a.stop_anchor
    fn.__doc__ = f">= {need} votes" + (f" without the {NAMES[drop]} vote" if drop else " of 6")
    return fn
