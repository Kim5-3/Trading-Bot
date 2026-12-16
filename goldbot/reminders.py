"""Expiry reminders: dates when something the bot needs runs out (a data plan, a token).

Listed in config.yaml (expiry_reminders). Telegram reminds 30, 7 and 1 days before, and once after
the date has passed. Only names, dates and your notes are stored - never a key or token itself.
"""
from __future__ import annotations

from datetime import date, datetime

STEPS = (1, 7, 30)  # reminder points, days before the date


def days_left(d, now: datetime) -> int:
    return (date.fromisoformat(str(d)) - now.date()).days


def status(items: list[dict], now: datetime) -> list[dict]:
    """Each reminder with days left and a state: ok (> 30 days), warn (30 days or less), fail (date passed)."""
    out = []
    for r in items:
        left = days_left(r["date"], now)
        out.append({"name": str(r["name"]), "date": str(r["date"]), "note": str(r.get("note") or ""),
                    "days_left": left, "state": "fail" if left < 0 else "warn" if left <= STEPS[-1] else "ok"})
    return sorted(out, key=lambda x: x["days_left"])


def step(left: int) -> str | None:
    """Which reminder point has been reached: 'expired', '1', '7', '30' or None (more than 30 days left).
    Only the nearest point is returned, so a late start sends one reminder, not three."""
    if left < 0:
        return "expired"
    return next((str(n) for n in STEPS if left <= n), None)


def message(r: dict) -> str:
    left = r["days_left"]
    when = ("has run out" if left < 0 else "runs out today" if left == 0 else
            "runs out tomorrow" if left == 1 else f"runs out in {left} days")
    return f"⏰ {r['name']} {when} ({r['date']})." + (f"\n{r['note']}" if r["note"] else "")
