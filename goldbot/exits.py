"""Exit models for research: fixed target, break-even, partial take-profits (TP1/TP2/TP3), ATR trailing.

Conservative rules (same spirit as evaluator.py):
- Candles are BID prices. BUY exits at bid; SELL exits at ask (= bid + spread).
- Inside one candle the STOP is checked first: if the stop and any target are both touched, the
  remaining position is stopped out (tick order unknown).
- A stop moved by break-even or trailing only applies from the NEXT candle.
- Stops and market exits pay slippage; limit targets do not. Commission is charged once.
- A candle that OPENS beyond the stop (gap after a weekend, news or a data pause) fills at that open,
  not at the stop price: a stop order becomes a market order once price trades through it.
- Results are in R = money / planned loss (stop distance + 2x slippage, plus commission), so they are
  directly comparable with risk.net_r.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

MODELS = {
    "fixed": {"kind": "fixed"},                                     # one target at reward_risk
    "breakeven": {"kind": "breakeven", "be_at_r": 1.0},            # stop to entry after +1R
    "partial": {"kind": "partial", "targets": [1.0, 2.0, 3.0]},    # 1/3 at 1R, 2R, 3R; stop to entry after TP1
    "trail": {"kind": "trail", "start_r": 1.0, "trail_atr": 1.5},  # after +1R trail 1.5 ATR behind the best price
}


@dataclass
class ExitResult:
    outcome: str        # WIN / LOSS / EXPIRED / OPEN
    r_multiple: float | None
    exit_time: str | None
    hold_minutes: float | None
    reached_r: float    # best favourable move in R before the exit (for research)


def simulate_exit(direction: str, entry: float, sl: float, tp_r: float, model: dict, candles: pd.DataFrame,
                  candle_minutes: int, expires_at, spread: float, slippage: float, commission_per_lot: float,
                  tick_size: float, tick_value: float, atr: float, entry_time) -> ExitResult:
    """candles: BID candles starting at/after entry_time. tp_r: target for fixed/breakeven/trail(cap none)."""
    sign = 1 if direction == "BUY" else -1
    risk = abs(entry - sl)
    if risk <= 0 or candles is None or candles.empty:
        return ExitResult("OPEN", None, None, None, 0.0)
    kind = model["kind"]
    if kind == "partial":
        targets = [t * risk for t in model["targets"]]
    elif kind == "trail":
        targets = []
    else:
        targets = [tp_r * risk]
    frac_each = 1.0 / len(targets) if targets else 1.0
    stop = -risk               # stop level in favourable-price units relative to entry
    remaining = 1.0
    banked = 0.0               # sum of fraction x favourable move (price units), slippage included
    peak = 0.0
    hit_targets = 0
    step = pd.Timedelta(minutes=candle_minutes)
    start = pd.Timestamp(entry_time)
    exp = pd.Timestamp(expires_at)
    exit_kind, exit_t = None, None
    for c in candles.itertuples(index=False):
        t = pd.Timestamp(c.time)
        if t < start:
            continue
        if direction == "BUY":
            best, worst, last, opn = c.high - entry, c.low - entry, c.close - entry, c.open - entry
        else:
            best, worst, last = entry - (c.low + spread), entry - (c.high + spread), entry - (c.close + spread)
            opn = entry - (c.open + spread)
        if worst <= stop:                                    # stop first (conservative)
            fill = min(stop, opn)                            # gapped through the stop -> fill at the open
            banked += remaining * (fill - slippage)
            remaining, exit_kind, exit_t = 0.0, "sl", t
            break
        while hit_targets < len(targets) and best >= targets[hit_targets]:
            banked += frac_each * targets[hit_targets]       # limit fill, no slippage
            remaining -= frac_each
            hit_targets += 1
        peak = max(peak, best)
        if remaining <= 1e-9:
            remaining, exit_kind, exit_t = 0.0, "tp", t
            break
        # stop adjustments take effect from the next candle
        if kind == "breakeven" and peak >= model["be_at_r"] * risk:
            stop = max(stop, 0.0)
        elif kind == "partial" and hit_targets >= 1:
            stop = max(stop, 0.0)
        elif kind == "trail" and peak >= model["start_r"] * risk:
            stop = max(stop, peak - model["trail_atr"] * atr)
        if t + step >= exp:                                  # expiry: market exit at this candle's close
            banked += remaining * (last - slippage)
            remaining, exit_kind, exit_t = 0.0, "market", t + step
            break
    if exit_kind is None:
        return ExitResult("OPEN", None, None, None, round(peak / risk, 3))
    per_price = tick_value / tick_size
    money = (banked - slippage) * per_price - commission_per_lot          # entry slippage on the whole position
    planned = (risk + 2 * slippage) * per_price + commission_per_lot
    r = round(money / planned, 3)
    outcome = "EXPIRED" if exit_kind == "market" else ("WIN" if r > 0 else "LOSS")
    hold = (pd.Timestamp(exit_t) - start).total_seconds() / 60
    return ExitResult(outcome, r, pd.Timestamp(exit_t).isoformat(), round(hold, 1), round(peak / risk, 3))
