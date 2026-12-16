"""Pre-entry execution checklist for a manual trade in MT5 on the iPhone.

A BUY/SELL alert is NEVER an instruction to enter. Every active signal gets one final status and the list of
checks behind it. The best status is "READY FOR MANUAL REVIEW": all automatic checks pass and the user still
has to check the broker price and spread in MT5 and decide.

Statuses, worst first (the first one that applies wins):
  INVALIDATED            expired, invalidated, or price already at/through the stop or the target
  NEWS RESTRICTION       inside a high-impact news window
  NO TRADE               weekend gap or daily rollover window
  RISK LIMIT EXCEEDED    the account is too small for the smallest lot, or the daily loss / losing streak limit hit
  PRICE DISCREPANCY      the bot's price is stale or failed a data check, so it cannot be verified
  SPREAD TOO HIGH        the spread is too large compared with the stop distance
  ENTRY TOO LATE         price moved past the entry limit
  READY FOR MANUAL REVIEW  new signal, every automatic check passes
  ENTRY STILL VALID      older signal, price still inside the entry zone, every automatic check passes
"""
from __future__ import annotations

from datetime import datetime

from .risk import NO_TRADE_RISK, NO_TRADE_ROLLOVER, NO_TRADE_WEEKEND, OK, STATUS_TEXT

READY = "READY FOR MANUAL REVIEW"
STILL_VALID = "ENTRY STILL VALID"
TOO_LATE = "ENTRY TOO LATE"
DISCREPANCY = "PRICE DISCREPANCY"
SPREAD = "SPREAD TOO HIGH"
NEWS = "NEWS RESTRICTION"
RISK = "RISK LIMIT EXCEEDED"
INVALIDATED = "INVALIDATED"
NO_TRADE = "NO TRADE"

ORDER = (INVALIDATED, NEWS, NO_TRADE, RISK, DISCREPANCY, SPREAD, TOO_LATE)

HEADLINE = {
    READY: "All automatic checks pass. Do the MT5 checks below, then decide yourself.",
    STILL_VALID: "Price is still inside the entry zone. Do the MT5 checks below, then decide yourself.",
    TOO_LATE: "Price moved past the entry limit. Don't chase it.",
    DISCREPANCY: "The bot's price can't be verified right now. Don't enter from this screen.",
    SPREAD: "The spread is too wide for this stop. Wait or skip.",
    NEWS: "High-impact news window. Don't enter now.",
    RISK: "Your risk limits block this trade.",
    INVALIDATED: "This setup is no longer valid. Don't enter.",
    NO_TRADE: "No trade now.",
}

NEW_SIGNAL_MINUTES = 20   # a signal younger than this is "new" (READY), older ones are "STILL VALID"


def _item(check: str, state: str, detail: str) -> dict:
    return {"check": check, "state": state, "detail": detail}


def manual_checks(direction: str, price: float, entry_limit: float | None, sl: float, entry: float, s) -> list[dict]:
    """What the user must check in MT5 before entering (the bot cannot see the broker's prices)."""
    sl_dist = abs(entry - sl)
    max_spread = round(s.max_spread_fraction_of_sl * sl_dist, 2)
    out = [_item("MT5 price", "manual", f"MT5 {'Ask' if direction == 'BUY' else 'Bid'} within {s.max_price_discrepancy:g} of "
                 f"{price:.2f}. If it differs more, don't enter (price discrepancy)."),
           _item("MT5 spread", "manual", f"Spread shown in MT5 at most {max_spread:.2f} ({100 * s.max_spread_fraction_of_sl:g}% of the stop distance)."),
           _item("Stop and target", "manual", "Type the stop loss and take profit into the order before you send it.")]
    if entry_limit:
        out.insert(1, _item("Entry limit", "manual",
                            f"Don't enter {'above' if direction == 'BUY' else 'below'} {entry_limit:.2f}."))
    return out


def evaluate(sig: dict, chk: dict, s, now: datetime, *, stale: bool = False, data_warnings: list | None = None,
             news: str | None = None, timing: str | None = None, account_block: str | None = None,
             spread: float | None = None, regime: str | None = None) -> dict:
    """Final execution status and checklist for one active signal.
    chk = risk.entry_check(...) at the current price."""
    items, fails = [], set()

    def fail(status, check, detail):
        fails.add(status)
        items.append(_item(check, "fail", detail))

    exp = datetime.fromisoformat(sig["expires_at"]) if sig.get("expires_at") else None
    if exp and now >= exp:
        fail(INVALIDATED, "Signal expiry", f"Expired at {exp:%H:%M} UTC")
    elif exp:
        items.append(_item("Signal expiry", "ok", f"Valid until {exp:%a %H:%M} UTC"))
    if sig.get("invalidated_at"):
        fail(INVALIDATED, "Invalidation", f"Invalidated: {sig.get('invalidated_reason') or 'conditions changed'}")
    verdict = chk.get("verdict") or ""
    if "stop loss" in verdict or "take profit" in verdict:
        fail(INVALIDATED, "Price vs stop / target", verdict)
    if news:
        fail(NEWS, "News", f"Inside the news window: {news}")
    else:
        items.append(_item("News", "ok", "No high-impact news window now"))
    if timing in (NO_TRADE_WEEKEND, NO_TRADE_ROLLOVER):
        fail(NO_TRADE, "Market timing", "Weekend gap risk - market closes soon" if timing == NO_TRADE_WEEKEND
             else "Daily rollover window - spreads are wide")
    if sig.get("risk_status") == NO_TRADE_RISK:
        fail(RISK, "Risk", "Even the smallest lot risks more than your limit (set the balance in config.yaml)")
    elif sig.get("risk_status") not in (None, OK):
        fail(RISK, "Risk", f"Blocked: {sig['risk_status']}")
    elif account_block:
        fail(RISK, "Risk", "Account protection: " + STATUS_TEXT.get(account_block, account_block).replace("NO TRADE – ", "").lower())
    else:
        items.append(_item("Risk", "ok", "Within your risk limits" + (f" ({sig['lots']:g} lots)" if sig.get("lots") else "")))
    if stale:
        fail(DISCREPANCY, "Price data", "The bot's latest price is stale - it can't be trusted")
    elif data_warnings:
        fail(DISCREPANCY, "Price data", "Data check failed: " + "; ".join(data_warnings[:2]))
    else:
        items.append(_item("Price data", "ok", "Fresh, passed the data checks"))
    if spread is not None and sig.get("entry") is not None and sig.get("sl") is not None:
        limit = s.max_spread_fraction_of_sl * abs(sig["entry"] - sig["sl"])
        if spread > limit:
            fail(SPREAD, "Spread", f"Spread {spread:.2f} > {limit:.2f} allowed for this stop")
        else:
            items.append(_item("Spread", "ok", f"Data-feed spread {spread:.2f} (check MT5 too)"))
    if INVALIDATED not in fails:
        if chk.get("ok"):
            items.append(_item("Entry zone", "ok", verdict))
        else:
            fail(TOO_LATE, "Entry zone", verdict)
    if regime:
        items.append(_item("Market regime", "info", regime))

    status = next((x for x in ORDER if x in fails), None)
    if status is None:
        created = datetime.fromisoformat(sig["created_at"]) if sig.get("created_at") else now
        status = READY if (now - created).total_seconds() / 60 <= NEW_SIGNAL_MINUTES else STILL_VALID
    if status in (READY, STILL_VALID) and chk.get("price") is not None:
        items += manual_checks(sig["direction"], chk["price"], chk.get("entry_limit"), sig["sl"], sig["entry"], s)
    limits = {"max_price_discrepancy": s.max_price_discrepancy,
              "max_spread": round(s.max_spread_fraction_of_sl * abs(sig["entry"] - sig["sl"]), 2)
              if sig.get("entry") is not None and sig.get("sl") is not None else None}
    return {"status": status, "headline": HEADLINE[status], "can_review": status in (READY, STILL_VALID),
            "items": items, "expires_at": sig.get("expires_at"), "limits": limits}
