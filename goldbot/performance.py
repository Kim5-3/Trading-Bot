"""Performance statistics for live signal history and backtests.

All results are in R (multiples of the planned loss including costs). Confidence intervals are
included so small samples are not mistaken for an edge:
  - win rate: Wilson 95% interval
  - expectancy: 95% interval from the normal approximation (mean +- 1.96 * sd / sqrt(n))
  - p_value: one-sided test that expectancy > 0 (normal approximation; < 0.05 = significant, but
    remember that testing many variants produces some "significant" results by chance)
"""
from __future__ import annotations

import math
from collections import defaultdict

from .statistics import ratios, robustness, verdict

CLOSED = ("WIN", "LOSS", "EXPIRED")


def wilson(wins: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = wins / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return round(100 * (centre - half), 1), round(100 * (centre + half), 1)


def stats(rows: list[dict]) -> dict:
    closed = [r for r in rows if r.get("outcome") in CLOSED and r.get("r_multiple") is not None]
    rs = [float(r["r_multiple"]) for r in closed]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x <= 0]
    n = len(rs)
    equity = peak = max_dd = 0.0
    streak = max_streak = 0
    for x in rs:
        equity += x
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
        streak = streak + 1 if x <= 0 else 0
        max_streak = max(max_streak, streak)
    mean = sum(rs) / n if n else None
    sd = math.sqrt(sum((x - mean) ** 2 for x in rs) / (n - 1)) if n > 1 else None
    gross_win, gross_loss = sum(wins), -sum(losses)
    p_value = None
    if sd is not None and sd > 0:
        z = mean / (sd / math.sqrt(n))
        p_value = round(0.5 * math.erfc(z / math.sqrt(2)), 4)
    holds = [float(r["hold_minutes"]) for r in closed if r.get("hold_minutes") is not None]
    return {
        "signals": len(rows),
        "open": sum(1 for r in rows if r.get("outcome") == "OPEN"),
        "closed": n,
        "wins": len(wins),
        "losses": len(losses),
        "expired": sum(1 for r in closed if r["outcome"] == "EXPIRED"),
        "win_rate": round(100 * len(wins) / n, 1) if n else None,
        "win_rate_ci95": wilson(len(wins), n),
        "avg_win_r": round(sum(wins) / len(wins), 2) if wins else None,
        "avg_loss_r": round(sum(losses) / len(losses), 2) if losses else None,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,  # None = no losses yet
        "expectancy_r": round(mean, 3) if mean is not None else None,
        "expectancy_ci95": (round(mean - 1.96 * sd / math.sqrt(n), 3), round(mean + 1.96 * sd / math.sqrt(n), 3))
        if sd is not None else None,
        "p_value": p_value,
        "avg_hold_minutes": round(sum(holds) / len(holds), 1) if holds else None,
        "total_r": round(sum(rs), 2),
        "max_drawdown_r": round(max_dd, 2),
        "max_consecutive_losses": max_streak,
        "pnl": round(sum(float(r.get("pnl") or 0) for r in closed), 2),
        "reliable": n >= 100,
        **ratios(rs),
        "verdict": verdict(n, (round(mean - 1.96 * sd / math.sqrt(n), 3), round(mean + 1.96 * sd / math.sqrt(n), 3))
                           if sd is not None else None)[0],
    }


def _group(rows, key_fn):
    g = defaultdict(list)
    for r in rows:
        for k in key_fn(r):
            g[str(k)].append(r)
    return {k: stats(v) for k, v in sorted(g.items())}


def performance(rows: list[dict]) -> dict:
    names = lambda r: [p["name"] for p in (r.get("patterns") or []) if p.get("direction") != "neutral"] or ["(no candle pattern)"]
    charts = lambda r: [c["name"] for c in (r.get("chart_patterns") or []) if c.get("status") == "confirmed"] or ["(none)"]
    return {
        "overall": stats(rows),
        "robustness": robustness(rows),
        "tradable_only": stats([r for r in rows if r.get("risk_status") == "OK"]),
        "by_timeframe": _group(rows, lambda r: [r.get("timeframe")]),
        "by_direction": _group(rows, lambda r: [r.get("direction")]),
        "by_score": _group(rows, lambda r: [r.get("score")]),
        "by_session": _group(rows, lambda r: [r.get("session")]),
        "by_regime": _group(rows, lambda r: [r.get("regime")]),
        "by_trend": _group(rows, lambda r: [r.get("trend")]),
        "by_pattern": _group(rows, names),
        "by_chart_pattern": _group(rows, charts),
        "note": ("R = multiples of the planned loss including spread, slippage and commission. SL and TP touched in "
                 "the same candle = loss. Includes setups blocked by risk limits (hypothetical) unless "
                 "'tradable_only'. Fewer than 100 closed signals is too few to judge an edge."),
    }
