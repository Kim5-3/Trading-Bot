"""Entry / SL / TP, position sizing and every risk check. Never sizes up to 'make a trade fit',
never widens stops to recover, no martingale. All money figures include slippage and commission.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from .datasource import SymbolSpec

OK = "OK"
NO_TRADE_RISK = "NO_TRADE_RISK_LIMIT"
NO_TRADE_MARGIN = "NO_TRADE_MARGIN"
NO_TRADE_SPREAD = "NO_TRADE_SPREAD"
NO_TRADE_DAILY = "NO_TRADE_DAILY_LOSS"
NO_TRADE_COUNT = "NO_TRADE_DAILY_SIGNAL_LIMIT"
NO_TRADE_STREAK = "NO_TRADE_LOSS_STREAK"
NO_TRADE_WEEKLY = "NO_TRADE_WEEKLY_LOSS"
NO_TRADE_EVENT = "NO_TRADE_EVENT_RISK"
NO_TRADE_WEEKEND = "NO_TRADE_WEEKEND_GAP"
NO_TRADE_ROLLOVER = "NO_TRADE_ROLLOVER"
INVALID = "INVALID"

STATUS_TEXT = {
    OK: "Within risk limits",
    NO_TRADE_RISK: "NO TRADE – RISK LIMIT EXCEEDED",
    NO_TRADE_MARGIN: "NO TRADE – NOT ENOUGH MARGIN",
    NO_TRADE_SPREAD: "NO TRADE – SPREAD TOO WIDE",
    NO_TRADE_DAILY: "NO TRADE – DAILY LOSS LIMIT REACHED",
    NO_TRADE_COUNT: "NO TRADE – DAILY SIGNAL LIMIT REACHED",
    NO_TRADE_STREAK: "NO TRADE – LOSING STREAK PAUSE",
    NO_TRADE_WEEKLY: "NO TRADE – WEEKLY LOSS LIMIT REACHED",
    NO_TRADE_EVENT: "NO TRADE – HIGH-IMPACT NEWS WINDOW",
    NO_TRADE_WEEKEND: "NO TRADE – TOO CLOSE TO THE WEEKEND CLOSE (GAP RISK)",
    NO_TRADE_ROLLOVER: "NO TRADE – DAILY ROLLOVER (WIDE SPREADS)",
    INVALID: "NO TRADE – INVALID CALCULATION",
}


@dataclass
class TradePlan:
    direction: str
    entry: float
    sl: float
    tp: float
    sl_distance: float
    sl_basis: str               # "structure" or "ATR"
    reward_risk: float          # nominal TP distance / SL distance
    net_reward_risk: float      # after slippage + commission
    status: str
    status_text: str
    risk_amount: float          # allowed risk (balance x risk%)
    lots: float                 # 0 when not tradable
    potential_loss: float       # at SL incl. costs, for `lots`
    potential_profit: float     # at TP incl. costs, for `lots`
    min_lot_risk: float         # what the broker's smallest lot would lose at SL
    min_lot_margin: float
    loss_per_lot: float         # incl. costs
    spread: float
    slippage: float
    commission_per_lot: float
    entry_limit: float = 0.0    # do not enter beyond this price (BUY: above, SELL: below)

    def to_dict(self) -> dict:
        return asdict(self)


def _floor_step(value: float, step: float) -> float:
    steps = math.floor(value / step + 1e-9)
    decimals = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    return round(steps * step, decimals)


def plan_trade(direction: str, bid: float, ask: float, atr_value: float, spec: SymbolSpec, s,
               balance: float, stop_anchor: float | None = None, block: str | None = None) -> TradePlan:
    """s: Settings. block: a status from the engine (event/daily limits) that forbids trading now."""
    spread = max(ask - bid, 0.0)
    entry = ask if direction == "BUY" else bid
    sign = 1 if direction == "BUY" else -1
    min_dist = spec.stops_level * spec.point + spread

    # Stop: just beyond structure if that is 1..3 ATR away, otherwise ATR-based.
    basis = "ATR"
    sl_dist = atr_value * s.sl_atr_multiplier
    if stop_anchor is not None and math.isfinite(stop_anchor) and atr_value > 0:
        dist = (entry - stop_anchor) * sign + 0.2 * atr_value + spread
        if s.sl_min_atr * atr_value <= dist <= s.sl_max_atr * atr_value:
            sl_dist, basis = dist, "structure"
        elif 0 < dist < s.sl_min_atr * atr_value:
            sl_dist, basis = s.sl_min_atr * atr_value, "structure"
    sl_dist = max(sl_dist, min_dist)
    sl = round(entry - sign * sl_dist, spec.digits)
    tp = round(entry + sign * sl_dist * s.reward_risk, spec.digits)
    sl_dist = abs(entry - sl)

    per_price = spec.tick_value / spec.tick_size if spec.tick_size > 0 else float("nan")
    loss_per_lot = (sl_dist + 2 * s.slippage) * per_price + s.commission_per_lot
    win_per_lot = (abs(tp - entry) - s.slippage) * per_price - s.commission_per_lot
    risk_amount = balance * s.risk_percent / 100
    min_lot_risk = spec.volume_min * loss_per_lot
    margin_per_lot = spec.contract_size * entry / s.leverage
    net_rr = win_per_lot / loss_per_lot if loss_per_lot > 0 else float("nan")

    def plan(status, lots=0.0):
        return TradePlan(
            direction=direction, entry=round(entry, spec.digits), sl=sl, tp=tp,
            sl_distance=round(sl_dist, spec.digits), sl_basis=basis, reward_risk=s.reward_risk,
            net_reward_risk=round(net_rr, 2) if math.isfinite(net_rr) else 0.0,
            status=status, status_text=STATUS_TEXT[status], risk_amount=round(risk_amount, 2), lots=lots,
            potential_loss=round(lots * loss_per_lot, 2), potential_profit=round(lots * win_per_lot, 2),
            min_lot_risk=round(min_lot_risk, 2) if math.isfinite(min_lot_risk) else 0.0,
            min_lot_margin=round(spec.volume_min * margin_per_lot, 2),
            loss_per_lot=round(loss_per_lot, 2) if math.isfinite(loss_per_lot) else 0.0,
            spread=round(spread, spec.digits), slippage=s.slippage, commission_per_lot=s.commission_per_lot,
            entry_limit=round(entry + sign * sl_dist * s.max_entry_chase_r, spec.digits) if math.isfinite(sl_dist) else 0.0)

    valid = (all(math.isfinite(v) for v in (entry, sl, tp, atr_value, loss_per_lot, win_per_lot))
             and entry > 0 and sl > 0 and sl_dist > 0 and balance > 0 and loss_per_lot > 0
             and ((sl < entry < tp) if direction == "BUY" else (tp < entry < sl)))
    if not valid:
        return plan(INVALID)
    if block:
        return plan(block)
    if spread / sl_dist > s.max_spread_fraction_of_sl:
        return plan(NO_TRADE_SPREAD)
    lots = _floor_step(risk_amount / loss_per_lot, spec.volume_step)
    if lots < spec.volume_min:
        return plan(NO_TRADE_RISK)
    lots = min(lots, spec.volume_max)
    if lots * margin_per_lot > s.max_margin_fraction * balance:
        return plan(NO_TRADE_MARGIN)
    if lots * loss_per_lot > risk_amount + 1e-9:  # never exceed planned risk
        return plan(INVALID)
    return plan(OK, lots)


def net_r(direction: str, entry: float, exit_price: float, exit_kind: str, sl_distance: float,
          slippage: float, commission_per_lot: float, tick_size: float, tick_value: float) -> float:
    """Result in R (multiples of the planned loss incl. costs) for one exit.
    exit_kind: "tp" (limit fill, no exit slippage), "sl" or "market" (slippage on exit)."""
    per_price = tick_value / tick_size
    move = (exit_price - entry) * (1 if direction == "BUY" else -1)
    exit_slip = 0.0 if exit_kind == "tp" else slippage
    money = (move - slippage - exit_slip) * per_price - commission_per_lot
    risk = (sl_distance + 2 * slippage) * per_price + commission_per_lot
    return round(money / risk, 3)


def entry_check(direction: str, entry: float, sl: float, tp: float, bid: float, ask: float,
                max_chase_r: float) -> dict:
    """Is it still sensible to enter an active signal at today's price? For people who see the alert late.

    moved_r: how far the fill price has moved from the planned entry, in multiples of the planned stop
    distance (+ = in the trade's favour, i.e. a worse entry)."""
    sign = 1 if direction == "BUY" else -1
    price = ask if direction == "BUY" else bid
    risk = abs(entry - sl)
    limit = round(entry + sign * risk * max_chase_r, 2)
    out = {"price": price, "entry_limit": limit, "moved": None, "moved_r": None, "rr_now": None}
    if not (risk > 0 and math.isfinite(price) and price > 0):
        return {**out, "ok": False, "verdict": "No usable price to check against"}
    moved = (price - entry) * sign
    to_sl, to_tp = (price - sl) * sign, (tp - price) * sign
    out.update(moved=round(moved, 2), moved_r=round(moved / risk, 2),
               rr_now=round(to_tp / to_sl, 2) if to_sl > 0 and to_tp > 0 else None)
    side = "above" if direction == "BUY" else "below"
    if to_sl <= 0:
        return {**out, "ok": False, "verdict": "Price is at or beyond the stop loss - do not enter"}
    if to_tp <= 0:
        return {**out, "ok": False, "verdict": "Price already reached the take profit - do not enter"}
    if moved / risk > max_chase_r:
        return {**out, "ok": False, "verdict": f"Too late - price ran ${moved:.2f} past the entry, {side} the "
                                               f"{limit:.2f} limit. Entering now gives only 1:{out['rr_now']:g}"}
    if moved / risk < -0.5:
        return {**out, "ok": False, "verdict": "Price moved more than half-way to the stop - skip this one"}
    return {**out, "ok": True, "verdict": f"Still inside the entry zone - do not enter {side} {limit:.2f}"}


def time_block(now, s) -> str | None:
    """Market-timing protection (New York time, daylight saving handled):
    - no new trades in the last `weekend_block_minutes` before the Friday 17:00 close: a position held
      over the weekend can reopen far beyond its stop (gap risk)
    - no new trades from `rollover_block_minutes` before the daily 17:00 break until that long after the
      18:00 reopen: spreads widen sharply around the rollover."""
    from zoneinfo import ZoneInfo
    et = now.astimezone(ZoneInfo("America/New_York"))
    minute = et.hour * 60 + et.minute
    close, reopen = 17 * 60, 18 * 60
    if s.weekend_block_minutes and et.weekday() == 4 and close - s.weekend_block_minutes <= minute < close:
        return NO_TRADE_WEEKEND
    if s.rollover_block_minutes:
        before = close - s.rollover_block_minutes <= minute < close and et.weekday() in (0, 1, 2, 3)
        after = reopen <= minute < reopen + s.rollover_block_minutes and et.weekday() in (6, 0, 1, 2, 3)
        if before or after:
            return NO_TRADE_ROLLOVER
    return None

