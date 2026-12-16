"""Promotion and demotion rules for forward-tested strategies (and a health check for the live rules).

Reaching 100 trades is NOT enough. A strategy is only "ELIGIBLE FOR REVIEW" when every gate passes, and even
then nothing switches on by itself: the user decides and changes config.yaml. When the evidence gets worse the
status is downgraded automatically.

Statuses:
  FORWARD TESTING      fewer than MIN_JUDGE closed trades - too early to judge
  ON TRACK             no deterioration, but not every promotion gate passes yet
  ELIGIBLE FOR REVIEW  every gate passes (live rules: "SUPPORTED")
  UNDER WATCH          evidence deteriorated: average R <= 0, or the last RECENT trades average < RECENT_FLOOR
  DEMOTED              the whole 95% range of the average R is below zero

Promotion gates (all required):
  sample       >= MIN_PROMOTE closed trades
  edge         streak-aware (block bootstrap) 95% range for the average R above zero
  costs        still positive with spread and slippage doubled
  stability    both halves of the forward test positive
  regimes      no market regime with >= REGIME_MIN trades losing more than REGIME_FLOOR R per trade
  backtest     forward average R at least half the backtest's (when a backtest reference exists)
"""
from __future__ import annotations

from collections import defaultdict

from .regime import LABELS as REGIME_LABELS
from .statistics import NEGATIVE, block_bootstrap_ci, verdict

MIN_JUDGE = 30
MIN_PROMOTE = 100
RECENT = 30
RECENT_FLOOR = -0.25
REGIME_MIN = 15
REGIME_FLOOR = -0.2

TESTING = "FORWARD TESTING"
ON_TRACK = "ON TRACK"
ELIGIBLE = "ELIGIBLE FOR REVIEW"
WATCH = "UNDER WATCH"
DEMOTED = "DEMOTED"
RANK = {DEMOTED: 0, WATCH: 1, TESTING: 2, ON_TRACK: 3, ELIGIBLE: 4}

EXPLAIN = {
    TESTING: "Too early to judge - keep collecting trades.",
    ON_TRACK: "No warning signs, but not every promotion requirement is met yet.",
    ELIGIBLE: "Every promotion requirement passes. Nothing switches on by itself - you decide.",
    WATCH: "The results got worse. Downgraded automatically; keep watching before trusting it.",
    DEMOTED: "Losing beyond what luck explains. Not worth following.",
}


def _closed(rows):
    return [r for r in rows if r.get("outcome") in ("WIN", "LOSS", "EXPIRED") and r.get("r_multiple") is not None]


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _cost_r(r) -> float:
    """Spread + slippage (both ways) as a share of the stop distance: what doubling the costs would take away."""
    try:
        dist = abs(float(r["entry"]) - float(r["sl"]))
        return (float(r.get("spread") or 0) + 2 * float(r.get("slippage") or 0)) / dist if dist > 0 else 0.0
    except (KeyError, TypeError, ValueError):
        return 0.0


def _gate(name, ok, detail):
    return {"gate": name, "ok": bool(ok), "detail": detail}


def assess(rows: list[dict], reference_r: float | None = None, live: bool = False) -> dict:
    """Status, the promotion gates and the reasons, from closed forward-test (or live) results in time order."""
    closed = _closed(rows)
    rs = [float(r["r_multiple"]) for r in closed]
    n = len(rs)
    mean = _mean(rs)
    ci = block_bootstrap_ci(rs) if n >= 2 else None
    gates = [_gate("Sample", n >= MIN_PROMOTE, f"{n} of {MIN_PROMOTE} closed trades")]
    gates.append(_gate("Edge", ci is not None and ci[0] > 0,
                       "95% range " + (f"{ci[0]:+.2f} .. {ci[1]:+.2f}R" if ci else "not available yet")))
    costly = _mean([x - _cost_r(r) for x, r in zip(rs, closed)])
    gates.append(_gate("Costs", costly is not None and costly > 0,
                       "with costs doubled: " + (f"{costly:+.2f}R per trade" if costly is not None else "no trades")))
    half = n // 2
    a, b = _mean(rs[:half]), _mean(rs[half:])
    gates.append(_gate("Stability", half >= 10 and a is not None and b is not None and a > 0 and b > 0,
                       f"first half {a:+.2f}R, second half {b:+.2f}R" if half >= 10 else "needs 20+ trades"))
    by_reg = defaultdict(list)
    for x, r in zip(rs, closed):
        by_reg[r.get("regime") or "unknown"].append(x)
    bad = [f"{REGIME_LABELS.get(k, k)} {_mean(v):+.2f}R ({len(v)} trades)" for k, v in by_reg.items()
           if len(v) >= REGIME_MIN and _mean(v) < REGIME_FLOOR]
    gates.append(_gate("Regimes", n >= MIN_JUDGE and not bad,
                       ("losing in: " + ", ".join(bad)) if bad else
                       f"no regime with {REGIME_MIN}+ trades below {REGIME_FLOOR}R" if n >= MIN_JUDGE else "needs 30+ trades"))
    if reference_r is not None:
        gates.append(_gate("Backtest", mean is not None and mean >= reference_r / 2,
                           f"forward {mean:+.2f}R vs backtest {reference_r:+.2f}R (needs at least half)" if mean is not None
                           else f"backtest {reference_r:+.2f}R"))
    recent = _mean(rs[-RECENT:]) if n >= RECENT else None
    label, _ = verdict(n, ci)
    warnings = []
    if n < MIN_JUDGE:
        status = TESTING
    elif label == NEGATIVE:
        status = DEMOTED
        warnings.append("the whole 95% range is below zero")
    else:
        if mean is not None and mean <= 0:
            warnings.append(f"average {mean:+.2f}R per trade")
        if recent is not None and recent < RECENT_FLOOR:
            warnings.append(f"last {RECENT} trades average {recent:+.2f}R")
        status = WATCH if warnings else ELIGIBLE if all(g["ok"] for g in gates) else ON_TRACK
    shown = "SUPPORTED" if live and status == ELIGIBLE else status
    return {"status": shown, "explain": EXPLAIN[status] if not (live and status == ELIGIBLE)
            else "Every requirement passes on live results.",
            "closed": n, "expectancy_r": None if mean is None else round(mean, 3),
            "expectancy_block_ci95": ci, "recent_expectancy_r": None if recent is None else round(recent, 3),
            "gates": gates, "gates_passed": sum(g["ok"] for g in gates), "gates_total": len(gates),
            "warnings": warnings, "reference_r": reference_r}


def changed(previous: str | None, current: str) -> str | None:
    """'up' / 'down' when the status moved, else None."""
    if not previous or previous == current:
        return None
    norm = lambda x: ELIGIBLE if x == "SUPPORTED" else x
    return "up" if RANK.get(norm(current), 0) > RANK.get(norm(previous), 0) else "down"
