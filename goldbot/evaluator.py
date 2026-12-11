"""Decides WIN / LOSS / EXPIRED for a signal from the candles AFTER its entry.

Rules (deliberately conservative):
- Only candles that START at or after the entry time are used, so price moves from before the
  entry can never count (fixes late-entry bias). Use fine candles (M5) for accuracy.
- Candles are BID prices. BUY exits at bid: SL if low <= SL, TP if high >= TP.
  SELL exits at ask (bid + spread): SL if high + spread >= SL, TP if low + spread <= TP.
- If SL and TP are both touched inside one candle, it is a LOSS (order unknown).
- A candle that OPENS beyond the SL (price gap) exits at that open, not at the SL price.
- If neither is hit by `expires_at`, the signal EXPIRES at the close of the last CLOSED candle
  at/after expiry (market exit).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import pandas as pd


@dataclass
class Outcome:
    outcome: str                  # OPEN / WIN / LOSS / EXPIRED
    exit_time: str | None = None
    exit_price: float | None = None
    exit_kind: str | None = None  # tp / sl / market


def evaluate(direction: str, sl: float, tp: float, spread: float, candles: pd.DataFrame,
             candle_minutes: int, entry_time: datetime, expires_at: datetime, now: datetime) -> Outcome:
    if candles is None or candles.empty:
        return Outcome("OPEN")
    start = pd.Timestamp(entry_time)
    after = candles[candles["time"] >= start]
    step = pd.Timedelta(minutes=candle_minutes)
    for c in after.itertuples(index=False):
        t = pd.Timestamp(c.time)
        if direction == "BUY":
            hit_sl, hit_tp = c.low <= sl, c.high >= tp
        else:
            hit_sl, hit_tp = c.high + spread >= sl, c.low + spread <= tp
        if hit_sl:
            px = min(sl, float(c.open)) if direction == "BUY" else max(sl, float(c.open) + spread)
            return Outcome("LOSS", t.isoformat(), px, "sl")
        if hit_tp:
            return Outcome("WIN", t.isoformat(), tp, "tp")
        closed = t + step <= pd.Timestamp(now)
        if closed and t + step >= pd.Timestamp(expires_at):
            px = float(c.close) if direction == "BUY" else float(c.close) + spread
            return Outcome("EXPIRED", (t + step).isoformat(), px, "market")
    return Outcome("OPEN")
