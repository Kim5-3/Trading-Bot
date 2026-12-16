"""Why no signal: every checked candle is recorded once with its verdict and the reason, so a quiet day
can be told apart from a broken bot.

Kinds, in the order they are decided:
  signal     a BUY/SELL signal was sent
  no_trade   a setup qualified but a rule blocked it (risk, margin, news, daily limits, stale data)
  late       a setup qualified but the candle was first checked too long after it closed (a missed run)
  htf        enough votes, but against the higher-timeframe trend
  filter     enough votes, but stopped by a safety filter (abnormal volatility, session, regime, ...)
  near       a close call: one vote short of the minimum
  weak       no setup: fewer votes, or BUY and SELL votes tied

Nothing here changes a signal; it only explains them.
"""
from __future__ import annotations

from collections import Counter

from .votes import NAMES, vote_vector

KINDS = ("signal", "no_trade", "late", "htf", "filter", "near", "weak")
LABELS = {"signal": "signal sent", "no_trade": "blocked by a rule (NO TRADE)", "late": "found too late (missed run)",
          "htf": "against the higher-timeframe trend", "filter": "stopped by a safety filter",
          "near": "close call (one vote short)", "weak": "no setup"}


def classify(a, final: str, reason: str | None, fresh: bool, min_score: int) -> dict:
    """Verdict for one analysed candle. a = signals.Analysis after the quality filters."""
    d, score = a.direction, a.score
    missing = None
    if final in ("BUY", "SELL", "NO TRADE") and not fresh:
        kind, why = "late", "the candle closed too long before the bot checked it"
    elif final in ("BUY", "SELL"):
        kind, why = "signal", None
    elif final == "NO TRADE":
        kind, why = "no_trade", reason
    elif d and score >= min_score and a.blockers:
        kind = "htf" if "higher timeframe" in a.blockers[0].lower() else "filter"
        why = a.blockers[0]
    elif d and score == min_score - 1:
        kind, why = "near", (a.blockers[0] if a.blockers else None)
    else:
        kind = "weak"
        why = "BUY and SELL votes tied" if not d else f"best {score}/6"
    if d and kind in ("near", "htf", "filter"):
        missing = ", ".join(NAMES[v] for v, ok in vote_vector(a, d).items() if not ok) or None
    return {"direction": d, "score": int(score), "kind": kind, "reason": why, "missing": missing}


def summary(rows: list[dict], min_score: int = 5) -> dict:
    """Counts by kind, the most often missing vote in close calls, the latest close calls / blocked setups
    and one plain sentence."""
    counts = Counter(r["kind"] for r in rows)
    misses = Counter(m.strip() for r in rows if r["kind"] == "near" and r.get("missing") for m in r["missing"].split(","))
    notable = [r for r in rows if r["kind"] in ("near", "htf", "filter", "no_trade", "late")]
    out = {"checked": len(rows), "counts": {k: counts.get(k, 0) for k in KINDS},
           "most_missing": misses.most_common(1)[0][0] if misses else None,
           "recent": [{k: r.get(k) for k in ("timeframe", "candle_time", "direction", "score", "kind", "reason", "missing")}
                      for r in notable[-6:][::-1]]}
    out["headline"] = headline(out, min_score)
    return out


def headline(sm: dict, min_score: int = 5) -> str:
    c, n = sm["counts"], sm["checked"]
    if not n:
        return "No candles checked yet"
    if c["signal"]:
        head = f"{c['signal']} signal{'s' if c['signal'] > 1 else ''} from {n} candles checked"
    else:
        qualified = c["no_trade"] + c["late"] + c["htf"] + c["filter"]
        head = f"No signal: {qualified} of {n} candles had {min_score}+ votes"
    parts = []
    if c["near"]:
        parts.append(f"{c['near']} close call{'s' if c['near'] > 1 else ''} ({min_score - 1}/6)")
    for k in ("htf", "filter", "no_trade", "late"):
        if c[k]:
            parts.append(f"{c[k]} {LABELS[k]}")
    text = head + (" – " + ", ".join(parts) if parts else "")
    if sm.get("most_missing") and not c["signal"]:
        text += f". Most often missing: {sm['most_missing']}"
    return text
