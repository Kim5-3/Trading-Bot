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
from dataclasses import dataclass, replace
from datetime import timedelta

import numpy as np
import pandas as pd

from .config import HIGHER_TF, TIMEFRAME_MINUTES
from .db import session_of
from .exits import MODELS, simulate_exit
from .events import Event, event_risk
from .indicators import MIN_BARS, add_indicators
from .performance import performance, stats
from .statistics import bh_qvalues, robustness
from .risk import NO_TRADE_EVENT, plan_trade, time_block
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
    # exit management (signal rules unchanged)
    "break-even after +1R": {"_exit": "breakeven"},
    "TP1/TP2/TP3 (1R/2R/3R), BE after TP1": {"_exit": "partial"},
    "ATR trailing stop after +1R": {"_exit": "trail"},
}
ENTRY_DELAY_MINUTES = 5          # alert -> you place the trade in MT5 (GitHub runs can be later; see delay test)
DELAY_TEST = (0, 5, 15, 30)
COST_TEST = (1.0, 1.5, 2.0, 3.0)   # spread and slippage multipliers for the cost stress test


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


def precompute(df: pd.DataFrame, tf: str, htf_df: pd.DataFrame | None, progress=None,
               keep_all: bool = False) -> tuple[pd.DataFrame, list[BarAnalysis]]:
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
        if keep_all or max(a.bull_score, a.bear_score) >= 3 or a.blockers:
            out.append(BarAnalysis(i, a))
        if progress and i % 2000 == 0:
            progress(i, n)
    return ind, out


def _ns(df: pd.DataFrame) -> np.ndarray:
    """Candle open times as int64 NANOseconds (pandas may store us/ms units; Timestamp.value is ns)."""
    return pd.to_datetime(df["time"], utc=True).dt.tz_convert(None).to_numpy().astype("datetime64[ns]").astype("int64")


def simulate(ind: pd.DataFrame, bars: list[BarAnalysis], tf: str, settings, spec, events: list[Event] | None = None,
             overrides: dict | None = None, fine: pd.DataFrame | None = None, delay_minutes: int | None = None,
             setup=None, ctx: list[dict] | None = None) -> list[dict]:
    """Trades the live rules would have issued. Entry = first candle open at/after signal close + delay
    (fine M5 candles when available). The stop LEVEL from the alert is kept; targets are measured from the
    actual fill. Skipped when price already passed the stop by the time you could enter."""
    s = copy.copy(settings)
    ov = dict(overrides or {})
    model = MODELS[ov.pop("_exit", "fixed")]
    cost_mult = float(ov.pop("_cost_mult", 1.0))      # cost stress test: spread and slippage x this
    for k, v in ov.items():
        setattr(s, k, v)
    s.slippage = s.slippage * cost_mult
    delay = ENTRY_DELAY_MINUTES if delay_minutes is None else delay_minutes
    mins = TIMEFRAME_MINUTES[tf]
    ind_ns = _ns(ind)
    fine_ns = _ns(fine) if fine is not None and len(fine) else None
    open_until = {"BUY": -1, "SELL": -1}
    rows = []
    for b in bars:
        a, i = b.a, b.i
        anchor = a.stop_anchor
        if setup is None:                       # the live six-vote strategy
            d = a.direction
            if not d or max(a.bull_score, a.bear_score) < s.min_score:
                continue
        else:                                   # one independent setup (goldbot/setups.py)
            hit = setup(a, ctx[i])
            if not hit:
                continue
            d, anchor = hit
            if anchor is not None and not np.isfinite(anchor):
                anchor = None
            a = replace(a, direction=d)
        blockers = [x for x in a.blockers if "Abnormal" in x]
        htf_against = (d == "BUY" and a.htf_trend == "bearish") or (d == "SELL" and a.htf_trend == "bullish")
        if blockers or (s.require_htf_agreement and (htf_against or a.htf_trend == "unknown")):
            continue
        if i <= open_until[d]:
            continue
        t_close = pd.Timestamp(ind["time"].iloc[i]) + pd.Timedelta(minutes=mins)
        if quality_filters(a, s, t_close):
            continue
        if time_block(t_close.to_pydatetime(), s):
            continue  # weekend-gap / rollover window: the live bot would say NO TRADE
        if events:
            er = event_risk(events, t_close.to_pydatetime(), s.event_block_before_minutes, s.event_block_after_minutes, 0)
            if er.blocking:
                continue  # the live bot would not issue this signal
        bid = float(ind["close"].iloc[i])
        spread_pts = float(ind["spread"].iloc[i]) if "spread" in ind else 0
        spread = (spread_pts * spec.point if spread_pts > 0 else s.assumed_spread) * cost_mult
        atr_v = float(ind["atr"].iloc[i])
        plan = plan_trade(d, bid, bid + spread, atr_v, spec, s, s.account_balance, anchor)
        if plan.status == "INVALID":
            continue
        # ---- fill after the delay
        t_entry = t_close + pd.Timedelta(minutes=delay)
        if fine_ns is not None and fine_ns[0] <= t_entry.value <= fine_ns[-1]:
            src, smins, src_ns = fine, 5, fine_ns       # M5 candles: realistic fill and SL/TP order
        else:
            src, smins, src_ns = ind, mins, ind_ns
        j = int(np.searchsorted(src_ns, t_entry.value, side="left"))
        if j >= len(src):
            break
        fill_bid = float(src["open"].iloc[j])
        entry = fill_bid + spread if d == "BUY" else fill_bid
        sign = 1 if d == "BUY" else -1
        risk = (entry - plan.sl) * sign
        if risk <= 0.25 * atr_v:
            continue  # price already at/through the stop: you would not take this trade
        expires = t_close + pd.Timedelta(minutes=mins * s.signal_expiry_candles)
        k = int(np.searchsorted(src_ns, expires.value, side="left")) + 1
        after = src.iloc[j:k]
        res = simulate_exit(d, entry, plan.sl, s.reward_risk, model, after, smins, expires, spread, s.slippage,
                            s.commission_per_lot, spec.tick_size, spec.tick_value, atr_v,
                            pd.Timestamp(src["time"].iloc[j]))
        if res.outcome == "OPEN":
            break  # ran out of data
        open_until[d] = int(np.searchsorted(ind_ns, pd.Timestamp(res.exit_time).value, side="right")) - 1
        loss_money = (risk + 2 * s.slippage) * spec.tick_value / spec.tick_size + s.commission_per_lot
        rows.append({"timeframe": tf, "candle_time": a.candle_time, "time": t_close.isoformat(), "direction": d,
                     "score": max(a.bull_score, a.bear_score), "trend": a.trend, "regime": a.regime,
                     "htf_trend": a.htf_trend, "session": session_of(t_close.to_pydatetime()),
                     "entry": round(entry, 2), "sl": plan.sl, "sl_basis": plan.sl_basis, "risk_status": plan.status,
                     "outcome": res.outcome, "exit_time": res.exit_time, "r_multiple": res.r_multiple,
                     "hold_minutes": res.hold_minutes, "reached_r": res.reached_r,
                     "pnl": round(res.r_multiple * loss_money * spec.volume_min, 2),
                     "patterns": a.patterns, "chart_patterns": [c for c in a.chart_patterns if c["status"] == "confirmed"]})
    return rows


def split_bounds(ind: pd.DataFrame) -> dict:
    t = ind["time"]
    a, b = t.iloc[int(len(t) * 0.6)], t.iloc[int(len(t) * 0.8)]
    return {"train": (t.iloc[0], a), "validation": (a, b), "test": (b, t.iloc[-1] + pd.Timedelta(days=1))}


def by_split(rows: list[dict], bounds: dict) -> dict:
    out = {}
    for name, (lo, hi) in bounds.items():
        out[name] = [r for r in rows if lo.isoformat() <= r["time"] < hi.isoformat()]
    return out


MIN_SELECT_TRADES = 30


def _pick(results: dict, lo: str, hi: str) -> str | None:
    """Best variant by expectancy on [lo, hi) among those with enough trades and positive expectancy."""
    best, best_e = None, None
    for name, rows in results.items():
        part = [r for r in rows if lo <= r["time"] < hi]
        st = stats(part)
        if st["closed"] >= MIN_SELECT_TRADES and st["expectancy_r"] is not None and st["expectancy_r"] > 0:
            if best_e is None or st["expectancy_r"] > best_e:
                best, best_e = name, st["expectancy_r"]
    return best


def walk_forward(results: dict, ind: pd.DataFrame, folds: int = 4) -> dict:
    """Anchored walk-forward inside the first 80% (the final test stays untouched): for each fold, choose
    the variant on ALL data before the fold, then record how that choice did inside the fold."""
    t = ind["time"]
    end = int(len(t) * 0.8)
    first = int(end * 0.4)                       # first selection window = 40% of the 80%
    edges = [first + (end - first) * k // folds for k in range(folds + 1)]
    start_iso = t.iloc[0].isoformat()
    out, oos = [], []
    for k in range(folds):
        lo, hi = t.iloc[edges[k]].isoformat(), t.iloc[min(edges[k + 1], len(t) - 1)].isoformat()
        chosen = _pick(results, start_iso, lo)
        part = [r for r in results[chosen] if lo <= r["time"] < hi] if chosen else []
        oos += part
        out.append({"fold": k + 1, "select_until": lo, "test": [lo, hi], "chosen": chosen, "result": stats(part)})
    return {"method": "anchored, choose on all earlier data, test on the next block; final 20% untouched",
            "folds": out, "combined_out_of_sample": stats(oos), "robustness": robustness(oos)}


def compare(ind, bars, tf, settings, spec, events=None, fine=None) -> dict:
    """Run every variant; pick the best on VALIDATION expectancy; report the final test once."""
    bounds = split_bounds(ind)
    iso = {k: (lo.isoformat(), hi.isoformat()) for k, (lo, hi) in bounds.items()}
    results, table = {}, {}
    for name, ov in VARIANTS.items():
        rows = simulate(ind, bars, tf, settings, spec, events, ov, fine)
        parts = by_split(rows, bounds)
        results[name] = rows
        table[name] = {"overrides": ov, "train": stats(parts["train"]), "validation": stats(parts["validation"]),
                       "_parts": parts}
    eligible = {k: v for k, v in table.items() if v["validation"]["closed"] >= MIN_SELECT_TRADES
                and v["train"]["expectancy_r"] is not None and v["train"]["expectancy_r"] > 0}
    chosen = max(eligible, key=lambda k: eligible[k]["validation"]["expectancy_r"]) if eligible else None
    names = list(table)
    qs = dict(zip(names, bh_qvalues([table[k]["validation"]["p_value"] for k in names])))
    for k in names:
        table[k]["validation_q"] = qs[k]
    delays = {}
    base = "default (score>=5, 1:2, HTF filter)"
    for dl in DELAY_TEST:
        rows = simulate(ind, bars, tf, settings, spec, events, VARIANTS[base], fine, delay_minutes=dl)
        delays[f"{dl} min"] = stats([r for r in rows if r["time"] < iso["test"][0]])
    costs = {}
    cost_variant = chosen or base
    for m in COST_TEST:
        rows = simulate(ind, bars, tf, settings, spec, events, {**VARIANTS[cost_variant], "_cost_mult": m}, fine)
        costs[f"x{m:g}"] = stats([r for r in rows if r["time"] < iso["test"][0]])
    report = {
        "timeframe": tf, "bars": len(ind), "period": [ind["time"].iloc[0].isoformat(), ind["time"].iloc[-1].isoformat()],
        "split": {k: list(v) for k, v in iso.items()},
        "fills": (f"entry {ENTRY_DELAY_MINUTES} min after the signal candle closes, on "
                  f"{'M5' if fine is not None else tf} candles; spread, slippage and commission included"),
        "variants_tested": len(VARIANTS),
        "variants": {k: {"overrides": v["overrides"], "train": v["train"], "validation": v["validation"],
                         "validation_q": v["validation_q"]}
                     for k, v in table.items()},
        "chosen": chosen,
        "chosen_rule": (f"highest validation expectancy among variants with >= {MIN_SELECT_TRADES} validation trades "
                        "and positive train expectancy"),
        "final_test": stats(table[chosen]["_parts"]["test"]) if chosen else None,
        "final_test_robustness": robustness(table[chosen]["_parts"]["test"]) if chosen else None,
        "chosen_breakdown": performance(results[chosen]) if chosen else None,
        "walk_forward": walk_forward(results, ind),
        "entry_delay_test": {"variant": base, "period": "train + validation", "results": delays},
        "cost_test": {"variant": cost_variant, "period": "train + validation",
                      "method": "spread and slippage multiplied; x1 = the configured costs", "results": costs},
        "warning": ("Multiple-testing: the best of several variants is optimistic. Trust the FINAL TEST and the "
                    "walk-forward out-of-sample numbers, their confidence intervals, and only large samples (>= 100)."),
    }
    if not chosen:
        report["verdict"] = "No variant had positive train expectancy and enough validation trades - no edge found."
    else:
        rb = report["final_test_robustness"]
        report["verdict"] = f"Final test (unseen data): {rb['verdict']} - {rb['verdict_reason']}"
    return report
