"""Walk-forward backtesting with the SAME analysis, risk and evaluation code as the live bot.

Honesty rules built in:
- Indicators use only past data; the higher timeframe is taken from HTF candles that had CLOSED
  by the signal time (no look-ahead / repainting).
- Entry = signal candle close (+spread for BUY), evaluated from the next candle; SL+TP in the
  same candle = loss; spread, slippage and commission are charged on every trade.
- Chronological split: 60% train / 20% validation / 20% final test. Variants are compared on
  train+validation only; the final test is reported once for the chosen variant.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import timedelta

import numpy as np
import pandas as pd

from .config import HIGHER_TF, TIMEFRAME_MINUTES
from .db import session_of
from .evaluator import evaluate
from .events import Event, event_risk
from .indicators import MIN_BARS, add_indicators
from .performance import performance, stats
from .risk import NO_TRADE_EVENT, net_r, plan_trade
from .signals import analyze, quality_filters

ACTIVE = ["London", "London/NY overlap", "New York"]
VARIANTS = {
    "default (score>=5, 1:2, HTF filter)": {},
    # win rate vs payoff: a closer target wins more often but earns less per win
    "reward 1:1.5": {"reward_risk": 1.5},
    "reward 1:1": {"reward_risk": 1.0},
    "score>=4": {"min_score": 4, "watch_score": 3},
    "score>=6": {"min_score": 6},
    "no HTF filter": {"require_htf_agreement": False},
    "wider stop (2 ATR)": {"sl_atr_multiplier": 2.0, "sl_min_atr": 1.5},
    # quality filters (each alone, then together)
    "skip Asia session": {"sessions": ACTIVE},
    "London + overlap only": {"sessions": ["London", "London/NY overlap"]},
    "trend strength ADX>=20": {"min_adx": 20.0},
    "no chasing (<=1.5 ATR from EMA20)": {"max_extension_atr": 1.5},
    "EMA trend vote required": {"require_trend_vote": True},
    "combined filters": {"sessions": ACTIVE, "min_adx": 20.0, "max_extension_atr": 1.5, "require_trend_vote": True},
    "combined filters, 1:1.5": {"sessions": ACTIVE, "min_adx": 20.0, "max_extension_atr": 1.5,
                                "require_trend_vote": True, "reward_risk": 1.5},
}


@dataclass
class BarAnalysis:
    i: int
    a: object  # signals.Analysis computed with min_score=1, no HTF requirement


def resample(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    m = TIMEFRAME_MINUTES[tf]
    out = (df.set_index("time").resample(f"{m}min", origin="epoch" if m < 1440 else "start_day")
           .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum", "spread": "max"})
           .dropna().reset_index())
    return out


def precompute(df: pd.DataFrame, tf: str, htf_df: pd.DataFrame | None, progress=None) -> tuple[pd.DataFrame, list[BarAnalysis]]:
    """Analyse every bar once (expensive part); variants only re-decide from these results."""
    ind = add_indicators(df.reset_index(drop=True))
    htf = HIGHER_TF[tf]
    htf_src = htf_df if htf_df is not None else resample(df, htf)
    htf_ind = add_indicators(htf_src.reset_index(drop=True))
    htf_close = (htf_ind["time"] + pd.Timedelta(minutes=TIMEFRAME_MINUTES[htf])).to_numpy()
    bar_close = (ind["time"] + pd.Timedelta(minutes=TIMEFRAME_MINUTES[tf])).to_numpy()
    out = []
    n = len(ind)
    for i in range(MIN_BARS, n - 1):
        k = np.searchsorted(htf_close, bar_close[i], side="right")  # HTF candles closed by now
        htf_closed = htf_ind.iloc[max(0, k - 300):k]
        a = analyze(ind.iloc[max(0, i - 260):i + 1], tf, htf_closed, htf, min_score=1, watch_score=0,
                    require_htf=False)
        if max(a.bull_score, a.bear_score) >= 3 or a.blockers:
            out.append(BarAnalysis(i, a))
        if progress and i % 2000 == 0:
            progress(i, n)
    return ind, out


def simulate(ind: pd.DataFrame, bars: list[BarAnalysis], tf: str, settings, spec, events: list[Event] | None = None,
             overrides: dict | None = None) -> list[dict]:
    s = copy.copy(settings)
    for k, v in (overrides or {}).items():
        setattr(s, k, v)
    mins = TIMEFRAME_MINUTES[tf]
    open_until = {"BUY": -1, "SELL": -1}
    rows = []
    for b in bars:
        a, i = b.a, b.i
        d = a.direction
        if not d or max(a.bull_score, a.bear_score) < s.min_score:
            continue
        blockers = [x for x in a.blockers if "Abnormal" in x]
        htf_against = (d == "BUY" and a.htf_trend == "bearish") or (d == "SELL" and a.htf_trend == "bullish")
        if blockers or (s.require_htf_agreement and (htf_against or a.htf_trend == "unknown")):
            continue
        if i <= open_until[d]:
            continue
        t_close = pd.Timestamp(ind["time"].iloc[i]) + pd.Timedelta(minutes=mins)
        if quality_filters(a, s, t_close):
            continue
        block = None
        if events:
            er = event_risk(events, t_close.to_pydatetime(), s.event_block_before_minutes, s.event_block_after_minutes, 0)
            block = NO_TRADE_EVENT if er.blocking else None
        if block:
            continue  # the live bot would not issue this signal
        bid = float(ind["close"].iloc[i])
        spread_pts = float(ind["spread"].iloc[i]) if "spread" in ind else 0
        spread = spread_pts * spec.point if spread_pts > 0 else s.assumed_spread
        plan = plan_trade(d, bid, bid + spread, float(ind["atr"].iloc[i]), spec, s, s.account_balance, a.stop_anchor)
        if plan.status == "INVALID":
            continue
        expires = t_close + pd.Timedelta(minutes=mins * s.signal_expiry_candles)
        after = ind.iloc[i + 1:i + 2 + s.signal_expiry_candles]
        out = evaluate(d, plan.sl, plan.tp, spread, after, mins, t_close.to_pydatetime(), expires.to_pydatetime(),
                       pd.Timestamp(after["time"].iloc[-1]).to_pydatetime() + timedelta(minutes=mins))
        if out.outcome == "OPEN":
            break  # ran out of data
        exit_idx = int(after.index[after["time"] <= pd.Timestamp(out.exit_time)][-1])
        open_until[d] = exit_idx
        r = net_r(d, plan.entry, out.exit_price, out.exit_kind, plan.sl_distance, s.slippage, s.commission_per_lot,
                  spec.tick_size, spec.tick_value)
        rows.append({"timeframe": tf, "candle_time": a.candle_time, "time": t_close.isoformat(), "direction": d,
                     "score": max(a.bull_score, a.bear_score), "trend": a.trend, "regime": a.regime,
                     "htf_trend": a.htf_trend, "session": session_of(t_close.to_pydatetime()),
                     "entry": plan.entry, "sl": plan.sl, "tp": plan.tp, "sl_basis": plan.sl_basis,
                     "risk_status": plan.status, "outcome": out.outcome, "exit_time": out.exit_time,
                     "r_multiple": r, "pnl": round(r * plan.potential_loss, 2),
                     "patterns": a.patterns, "chart_patterns": [c for c in a.chart_patterns if c["status"] == "confirmed"]})
    return rows


def split_bounds(ind: pd.DataFrame) -> dict:
    t = ind["time"]
    a, b = t.iloc[int(len(t) * 0.6)], t.iloc[int(len(t) * 0.8)]
    return {"train": (t.iloc[0], a), "validation": (a, b), "test": (b, t.iloc[-1] + pd.Timedelta(days=1))}


def by_split(rows: list[dict], bounds: dict) -> dict:
    out = {}
    for name, (lo, hi) in bounds.items():
        part = [r for r in rows if lo.isoformat() <= r["time"] < hi.isoformat()]
        out[name] = part
    return out


def compare(ind, bars, tf, settings, spec, events=None) -> dict:
    """Run every variant; pick the best on VALIDATION expectancy (>= 30 trades); report test once."""
    bounds = split_bounds(ind)
    results = {}
    for name, ov in VARIANTS.items():
        rows = simulate(ind, bars, tf, settings, spec, events, ov)
        parts = by_split(rows, bounds)
        results[name] = {"overrides": ov, "train": stats(parts["train"]), "validation": stats(parts["validation"]),
                         "_rows": rows, "_parts": parts}
    eligible = {k: v for k, v in results.items() if v["validation"]["closed"] >= 30
                and v["train"]["expectancy_r"] is not None and v["train"]["expectancy_r"] > 0}
    chosen = max(eligible, key=lambda k: eligible[k]["validation"]["expectancy_r"]) if eligible else None
    report = {
        "timeframe": tf, "bars": len(ind), "period": [ind["time"].iloc[0].isoformat(), ind["time"].iloc[-1].isoformat()],
        "split": {k: [lo.isoformat(), hi.isoformat()] for k, (lo, hi) in bounds.items()},
        "variants_tested": len(VARIANTS),
        "variants": {k: {"overrides": v["overrides"], "train": v["train"], "validation": v["validation"]}
                     for k, v in results.items()},
        "chosen": chosen,
        "chosen_rule": "highest validation expectancy among variants with >= 30 validation trades and positive train expectancy",
        "final_test": stats(results[chosen]["_parts"]["test"]) if chosen else None,
        "chosen_breakdown": performance(results[chosen]["_rows"]) if chosen else None,
        "warning": ("Multiple-testing: the best of several variants is optimistic. Trust the FINAL TEST numbers, "
                    "their confidence intervals, and only if the sample is large (>= 100 trades)."),
    }
    if not chosen:
        report["verdict"] = "No variant had positive train expectancy and enough validation trades - no edge found."
    else:
        ft = report["final_test"]
        lo = (ft.get("expectancy_ci95") or [None])[0]
        report["verdict"] = (
            "Positive and statistically supported on unseen data" if lo is not None and lo > 0 else
            "Not proven: final-test expectancy interval includes zero or below" if ft["closed"] else
            "Final test period produced no trades")
    return report
