"""Account protection: one clear state for the whole account, worked out on every run.

States, most serious first:
  TRADING DISABLED   the losing-streak pause is on, or the bot's prices can't be trusted (stale or failed)
  WEEKLY LOSS LIMIT  this week's closed losses reached weekly_max_loss_percent (Monday 00:00 UTC onward)
  DAILY LOSS LIMIT   today's closed losses reached daily_max_loss_percent (UTC day)
  MARGIN WARNING     the balance in config.yaml is too small for the smallest lot (margin above
                     max_margin_fraction of the balance), so signals can only be followed on demo
  CAUTION            half of the daily or weekly limit used, or one loss away from the streak pause
  NORMAL             none of the above

Losses are counted only from signals that were within the risk limits (the trades you could take),
as R multiples x risk_percent. The state only pauses new signals and warns; it never touches a trade.
"""
from __future__ import annotations

from datetime import datetime, timedelta

DISABLED = "TRADING DISABLED"
WEEKLY = "WEEKLY LOSS LIMIT"
DAILY = "DAILY LOSS LIMIT"
MARGIN = "MARGIN WARNING"
CAUTION = "CAUTION"
NORMAL = "NORMAL"
ORDER = (DISABLED, WEEKLY, DAILY, MARGIN, CAUTION, NORMAL)


def day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def week_start(now: datetime) -> datetime:
    return day_start(now) - timedelta(days=now.weekday())


def losses(closed_ok: list[dict], now: datetime) -> dict:
    """closed_ok: closed OK-status signals sorted by outcome_time.
    Returns loss so far today / this week (in R, positive numbers) and the current losing streak."""
    day, week = day_start(now).isoformat(), week_start(now).isoformat()
    lost = lambda since: -sum(min(r.get("r_multiple") or 0, 0) for r in closed_ok if (r.get("outcome_time") or "") >= since)
    streak = 0
    for r in reversed(closed_ok):
        if (r.get("r_multiple") or 0) > 0:
            break
        streak += 1
    last_today = bool(closed_ok) and (closed_ok[-1].get("outcome_time") or "") >= day
    return {"day_r": round(lost(day), 2), "week_r": round(lost(week), 2), "streak": streak, "streak_today": last_today}


def min_lot_margin(price: float | None, contract_size: float, volume_min: float, leverage: float) -> float | None:
    if not price:
        return None
    return price * contract_size * volume_min / leverage


def assess(s, loss: dict, *, data_ok: bool = True, price: float | None = None) -> dict:
    """The protection state, the reasons, and how much of each limit is used (percent of the balance)."""
    day_pct = loss["day_r"] * s.risk_percent
    week_pct = loss["week_r"] * s.risk_percent
    streak_on = loss["streak"] >= s.max_consecutive_losses and loss["streak_today"]
    margin = min_lot_margin(price, s.contract_size, s.volume_min, s.leverage)
    margin_short = margin is not None and margin > s.max_margin_fraction * s.account_balance
    reasons: dict[str, str] = {}
    if streak_on:
        reasons[DISABLED] = f"{loss['streak']} losses in a row – new signals paused until tomorrow (UTC)"
    if not data_ok:
        reasons.setdefault(DISABLED, "The bot's prices are stale or failed – no new signals until data is live")
    if week_pct >= s.weekly_max_loss_percent:
        reasons[WEEKLY] = f"Lost {week_pct:.1f}% this week (limit {s.weekly_max_loss_percent:g}%) – paused until Monday"
    if day_pct >= s.daily_max_loss_percent:
        reasons[DAILY] = f"Lost {day_pct:.1f}% today (limit {s.daily_max_loss_percent:g}%) – paused until tomorrow (UTC)"
    if margin_short:
        reasons[MARGIN] = (f"The smallest lot ({s.volume_min:g}) needs more margin than "
                           f"{100 * s.max_margin_fraction:g}% of the balance in config.yaml – follow signals on demo only")
    caution = []
    if day_pct >= s.daily_max_loss_percent / 2 and DAILY not in reasons:
        caution.append(f"{day_pct:.1f}% of the {s.daily_max_loss_percent:g}% daily limit used")
    if week_pct >= s.weekly_max_loss_percent / 2 and WEEKLY not in reasons:
        caution.append(f"{week_pct:.1f}% of the {s.weekly_max_loss_percent:g}% weekly limit used")
    if s.max_consecutive_losses > 1 and loss["streak"] == s.max_consecutive_losses - 1:
        caution.append(f"{loss['streak']} losses in a row – one more pauses new signals")
    if caution:
        reasons[CAUTION] = "; ".join(caution)
    state = next((x for x in ORDER if x in reasons), NORMAL)
    return {"state": state, "reason": reasons.get(state, "Within all account limits"),
            "other": [v for k, v in reasons.items() if k != state],
            "day_used_pct": round(day_pct, 2), "week_used_pct": round(week_pct, 2),
            "daily_limit_pct": s.daily_max_loss_percent, "weekly_limit_pct": s.weekly_max_loss_percent,
            "streak": loss["streak"], "streak_limit": s.max_consecutive_losses,
            "blocks_new_signals": state in (DISABLED, WEEKLY, DAILY)}


def worse(prev: str | None, new: str) -> bool:
    """True if `new` is more serious than `prev`."""
    if prev not in ORDER:
        return new != NORMAL
    return ORDER.index(new) < ORDER.index(prev)
