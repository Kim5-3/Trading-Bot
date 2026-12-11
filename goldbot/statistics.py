"""Robustness statistics for a list of trade results in R.

Everything here is deterministic (fixed random seed) so the same trades always give the same numbers.

  - block bootstrap 95% range for the average R: resamples runs of consecutive trades, so streaky
    results (wins and losses that cluster) are not treated as independent coin flips
  - Monte Carlo: the same trades in thousands of random orders -> how deep the drawdown and how long
    the losing streak could realistically have been, and how often the total was still negative
  - Benjamini-Hochberg q-values: corrects p-values when many rules were tested at once
  - verdict: one plain label so a small or lucky sample is not mistaken for an edge

None of this predicts the future. It only says how much the PAST results could be explained by luck.
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

SEED = 20261211
REPS = 2000
MIN_TRADES = 30        # below this: insufficient data, no verdict
SUPPORTED_TRADES = 100  # a positive result needs at least this many trades to be called supported

INSUFFICIENT = "Insufficient data"
NEGATIVE = "Negative expectancy"
INCONCLUSIVE = "Inconclusive"
PROMISING = "Promising but unconfirmed"
SUPPORTED = "Statistically supported positive expectancy"
VERDICTS = (INSUFFICIENT, NEGATIVE, INCONCLUSIVE, PROMISING, SUPPORTED)


def _r(x, nd=3):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), nd)


def block_bootstrap_ci(rs, reps: int = REPS, seed: int = SEED, block: int | None = None):
    """95% range for the average R using a circular moving-block bootstrap."""
    x = np.asarray(rs, dtype=float)
    n = len(x)
    if n < 2:
        return None
    b = block or max(1, round(n ** (1 / 3)))
    rng = np.random.default_rng(seed)
    k = math.ceil(n / b)
    starts = rng.integers(0, n, size=(reps, k))
    idx = (starts[:, :, None] + np.arange(b)[None, None, :]) % n
    means = x[idx.reshape(reps, -1)[:, :n]].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return _r(lo), _r(hi)


def _drawdown_and_streak(paths: np.ndarray):
    eq = np.cumsum(paths, axis=1)
    peak = np.maximum.accumulate(np.concatenate([np.zeros((len(paths), 1)), eq], axis=1), axis=1)[:, 1:]
    dd = (peak - eq).max(axis=1)
    loss = paths <= 0
    streak = np.zeros(len(paths), dtype=int)
    run = np.zeros(len(paths), dtype=int)
    for j in range(paths.shape[1]):
        run = np.where(loss[:, j], run + 1, 0)
        streak = np.maximum(streak, run)
    return dd, streak, eq[:, -1]


def monte_carlo(rs, reps: int = REPS, seed: int = SEED, horizon: int | None = None) -> dict | None:
    """Reshuffle (with replacement) the trade results. horizon = number of future trades to simulate
    (default: as many as were observed)."""
    x = np.asarray(rs, dtype=float)
    n = len(x)
    if n < 2:
        return None
    h = horizon or n
    rng = np.random.default_rng(seed)
    paths = x[rng.integers(0, n, size=(reps, h))]
    dd, streak, total = _drawdown_and_streak(paths)
    return {
        "trades": h,
        "runs": reps,
        "max_drawdown_r": {"median": _r(np.median(dd), 2), "p95": _r(np.percentile(dd, 95), 2)},
        "losing_streak": {"median": int(np.median(streak)), "p95": int(np.percentile(streak, 95))},
        "total_r": {"p5": _r(np.percentile(total, 5), 2), "median": _r(np.median(total), 2),
                    "p95": _r(np.percentile(total, 95), 2)},
        "chance_negative_pct": _r(100 * float((total < 0).mean()), 1),
    }


def bh_qvalues(pvalues: list) -> list:
    """Benjamini-Hochberg false-discovery-rate q-values. None p-values stay None and are not counted."""
    idx = [i for i, p in enumerate(pvalues) if p is not None]
    m = len(idx)
    out = [None] * len(pvalues)
    if not m:
        return out
    order = sorted(idx, key=lambda i: pvalues[i])
    q_prev = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        q_prev = min(q_prev, pvalues[i] * m / rank)
        out[i] = round(min(q_prev, 1.0), 4)
    return out


def ratios(rs) -> dict:
    """Per-trade Sharpe and Sortino (mean / spread of results, no annualising) and recovery factor."""
    x = np.asarray(rs, dtype=float)
    n = len(x)
    if n < 2:
        return {"sharpe_per_trade": None, "sortino_per_trade": None, "recovery_factor": None}
    mean, sd = x.mean(), x.std(ddof=1)
    down = np.sqrt(np.mean(np.minimum(x, 0.0) ** 2))
    eq = np.cumsum(x)
    dd = float((np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:] - eq).max())
    return {"sharpe_per_trade": _r(mean / sd) if sd > 0 else None,
            "sortino_per_trade": _r(mean / down) if down > 0 else None,
            "recovery_factor": _r(eq[-1] / dd, 2) if dd > 0 else None}


def verdict(n: int, ci, q: float | None = None) -> tuple[str, str]:
    """(label, reason). ci = 95% range for the average R. q = multiple-testing-corrected p-value, if
    this result was picked from several tested rules."""
    if n < MIN_TRADES or not ci:
        return INSUFFICIENT, f"{n} closed trades - at least {MIN_TRADES} are needed before judging anything"
    lo, hi = ci
    if hi < 0:
        return NEGATIVE, "the whole 95% range is below zero - this lost money beyond what luck explains"
    if lo > 0:
        if n < SUPPORTED_TRADES:
            return PROMISING, f"95% range above zero, but only {n} trades (need {SUPPORTED_TRADES})"
        if q is not None and q >= 0.05:
            return PROMISING, f"95% range above zero, but after allowing for the many rules tested q = {q}"
        return SUPPORTED, "95% range above zero on a large sample - still no guarantee for the future"
    return INCONCLUSIVE, "the 95% range includes zero - could be luck either way"


def by_year(rows: list[dict]) -> dict:
    g = defaultdict(list)
    for r in rows:
        if r.get("r_multiple") is not None and r.get("outcome") in ("WIN", "LOSS", "EXPIRED"):
            g[str(r.get("time") or r.get("candle_time") or r.get("created_at") or "?")[:4]].append(float(r["r_multiple"]))
    return {y: {"closed": len(v), "total_r": round(sum(v), 2), "expectancy_r": round(sum(v) / len(v), 3),
                "win_rate": round(100 * sum(1 for x in v if x > 0) / len(v), 1)} for y, v in sorted(g.items())}


def robustness(rows: list[dict], q: float | None = None, horizon: int | None = 100) -> dict:
    """Full robustness block for one set of trades (heavier than performance.stats - use for headline
    results only)."""
    rs = [float(r["r_multiple"]) for r in rows
          if r.get("outcome") in ("WIN", "LOSS", "EXPIRED") and r.get("r_multiple") is not None]
    ci = block_bootstrap_ci(rs)
    label, reason = verdict(len(rs), ci, q)
    return {"closed": len(rs), "expectancy_block_ci95": ci, "q_value": q, "verdict": label,
            "verdict_reason": reason, **ratios(rs), "monte_carlo": monte_carlo(rs, horizon=horizon) if len(rs) >= MIN_TRADES else None,
            "by_year": by_year(rows)}
