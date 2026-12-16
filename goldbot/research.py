"""Research command line. Results are written to site/data/ so the iPhone app can show them.

  python -m goldbot.research history  --tf M15 --bars 20000   download & cache candles (research/data/)
  python -m goldbot.research compare  --tf M15                 strategy variants, train/validation/test
  python -m goldbot.research patterns --tf M15                 every pattern's own historical record
  python -m goldbot.research events   --tf M5                  gold's reaction to FOMC / your events

Uses the data_source in config.yaml (twelvedata needs TWELVEDATA_API_KEY; free plan = 800
requests/day, each request returns up to 5000 candles). Nothing is invented: if data is missing
the command says so.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import events as ev
from .backtest import compare, precompute, simulate
from .config import HIGHER_TF, ROOT, TIMEFRAME_MINUTES, load_env, load_settings, secret
from .datasource import DataSourceError, build_source, clean_candles
from .engine import _clean, write_json
from .evaluator import evaluate
from .indicators import add_indicators
from .regime import add_regime
from .chartpatterns import detect_chart_patterns
from .patterns import PATTERN_RULES, detect_patterns
from .chartpatterns import PATTERN_RULES as CHART_RULES
from .performance import stats
from .risk import net_r, plan_trade

DATA = ROOT / "research" / "data"


def cache_path(tf: str) -> Path:
    return DATA / f"XAUUSD_{tf}.csv"


def load_cached(tf: str) -> pd.DataFrame | None:
    p = cache_path(tf)
    if not p.exists():
        return None
    df = pd.read_csv(p)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df, removed = clean_candles(df, tf)
    if any(removed.values()):
        print(f"{tf}: removed {removed} before use")
    return df


def cmd_history(source, s, tf: str, bars: int) -> pd.DataFrame:
    """Download up to `bars` candles, paging backwards 5000 at a time, merged with the cache."""
    frames, end = [], None
    remaining = bars
    while remaining > 0:
        want = min(remaining, 5000)
        try:
            df = source.candles(tf, want, end_date=end)
        except DataSourceError as exc:
            print(f"{tf}: stopped paging ({exc})")
            break
        raw = getattr(source, "last_raw_count", len(df))        # rows sent, before weekend cleaning
        first = getattr(source, "last_raw_first", df["time"].iloc[0] if len(df) else None)
        if len(df):
            frames.append(df)
        remaining -= raw
        if raw < want or first is None:
            break  # no more history
        end = (first - pd.Timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
    old = load_cached(tf)
    allf = pd.concat(([old] if old is not None else []) + frames)
    allf = allf.drop_duplicates("time").sort_values("time").reset_index(drop=True)
    now = datetime.now(timezone.utc)
    allf = allf[allf["time"] + pd.Timedelta(minutes=TIMEFRAME_MINUTES[tf]) <= now]  # closed only
    DATA.mkdir(parents=True, exist_ok=True)
    allf.to_csv(cache_path(tf), index=False)
    print(f"{tf}: {len(allf)} candles cached ({allf['time'].iloc[0]} -> {allf['time'].iloc[-1]}), "
          f"API requests this run: {getattr(source, 'requests_made', 'n/a')}")
    return allf


def _need(tf):
    df = load_cached(tf)
    if df is None or len(df) < 1000:
        sys.exit(f"Not enough cached {tf} history. Run first:  python -m goldbot.research history --tf {tf} --bars 20000")
    return df


def precompute_cached(df, tf, htf, keep_all=False):
    """precompute() with a disk cache keyed by the data AND the analysis source code, so a change to
    any analysis module or to the candles forces a fresh run (never stale results)."""
    import hashlib
    import pickle
    h = hashlib.sha256()
    h.update(pd.util.hash_pandas_object(df[["time", "open", "high", "low", "close"]], index=False).values.tobytes())
    if htf is not None:
        h.update(pd.util.hash_pandas_object(htf[["time", "open", "high", "low", "close"]], index=False).values.tobytes())
    for mod in ("signals", "structure", "patterns", "chartpatterns", "indicators", "regime", "backtest"):
        h.update((ROOT / "goldbot" / f"{mod}.py").read_bytes())
    h.update(f"{tf}{keep_all}".encode())
    path = ROOT / "research" / "cache" / f"pre_{tf}_{h.hexdigest()[:16]}.pkl"
    if path.exists():
        with path.open("rb") as f:
            return pickle.load(f)
    print(f"Analysing {len(df)} {tf} candles (cached afterwards)...")
    res = precompute(df, tf, htf, progress=lambda i, n: print(f"  {i}/{n}"), keep_all=keep_all)
    path.parent.mkdir(parents=True, exist_ok=True)
    for old in path.parent.glob(f"pre_{tf}_*.pkl"):
        old.unlink()
    with path.open("wb") as f:
        pickle.dump(res, f)
    return res


def _events_list(s, now):
    events, status = ev.refresh(ROOT / "research" / "events_cache.json", ROOT / "events.yaml", now, max_age_hours=24)
    return events, status


def cmd_compare(s, spec, tf):
    df = _need(tf)
    htf = load_cached(HIGHER_TF[tf])
    events, _ = _events_list(s, datetime.now(timezone.utc))
    fine = load_cached("M5")
    if fine is not None:
        print(f"Fills and exits on {len(fine)} M5 candles ({fine['time'].iloc[0]} -> {fine['time'].iloc[-1]})")
    ind, all_bars = precompute_cached(df, tf, htf, keep_all=True)
    bars = [b for b in all_bars if max(b.a.bull_score, b.a.bear_score) >= 3 or b.a.blockers]
    report = compare(ind, bars, tf, s, spec, events, fine)
    write_json(ROOT / "site" / "data" / f"backtest_{tf}.json", _clean(report))
    print(json.dumps(_clean({k: report[k] for k in ("period", "variants_tested", "chosen", "final_test", "verdict")}), indent=1))
    for name, v in report["variants"].items():
        t, va = v["train"], v["validation"]
        print(f"  {name:38s} train n={t['closed']:4d} E={t['expectancy_r']}  | valid n={va['closed']:4d} "
              f"E={va['expectancy_r']} WR={va['win_rate']}%")
    wf = report["walk_forward"]
    for f in wf["folds"]:
        r = f["result"]
        print(f"  WF fold {f['fold']}: chose {f['chosen']}  n={r['closed']} E={r['expectancy_r']}")
    c = wf["combined_out_of_sample"]
    print(f"  WF combined out-of-sample: n={c['closed']} E={c['expectancy_r']} CI={c['expectancy_ci95']} p={c['p_value']}")
    for label, rb in (("final test", report.get("final_test_robustness")), ("walk-forward", wf["robustness"])):
        if rb:
            mc = rb["monte_carlo"] or {}
            print(f"  {label}: {rb['verdict']} - block CI {rb['expectancy_block_ci95']}; next {mc.get('trades')} trades: "
                  f"drawdown median {mc.get('max_drawdown_r', {}).get('median')}R / bad case "
                  f"{mc.get('max_drawdown_r', {}).get('p95')}R, chance negative {mc.get('chance_negative_pct')}%")
    for k, v in report["entry_delay_test"]["results"].items():
        print(f"  delay {k:7s} n={v['closed']} E={v['expectancy_r']} WR={v['win_rate']}%")
    for k, v in report["cost_test"]["results"].items():
        print(f"  costs {k:5s} n={v['closed']} E={v['expectancy_r']} WR={v['win_rate']}%")
    return report


def cmd_strategies(s, spec, tf):
    """Each setup in goldbot/setups.py ALONE, with and without the higher-timeframe filter.
    Candidates = positive expectancy on BOTH train and validation with >= 30 trades each, decided before
    the final test is looked at. The final test is then reported for candidates only."""
    from .backtest import MIN_SELECT_TRADES, by_split, split_bounds, walk_forward
    from .performance import performance
    from .setups import SETUPS, add_context
    df = _need(tf)
    htf = load_cached(HIGHER_TF[tf])
    events, _ = _events_list(s, datetime.now(timezone.utc))
    fine = load_cached("M5")
    ind, bars = precompute_cached(df, tf, htf, keep_all=True)
    ctx = add_context(ind, tf).to_dict("records")
    bounds = split_bounds(ind)
    out, every = {}, {}
    for name, fn in SETUPS.items():
        for htf_on in (True, False):
            key = f"{name} | {'with' if htf_on else 'without'} HTF filter"
            rows = simulate(ind, bars, tf, s, spec, events, {"require_htf_agreement": htf_on}, fine, setup=fn, ctx=ctx)
            parts = by_split(rows, bounds)
            tr, va = stats(parts["train"]), stats(parts["validation"])
            cand = all(x["closed"] >= MIN_SELECT_TRADES and (x["expectancy_r"] or 0) > 0 for x in (tr, va))
            pv = performance(parts["train"] + parts["validation"])
            out[key] = {"setup": name, "rule": (fn.__doc__ or "").strip(), "htf_filter": htf_on,
                        "train": tr, "validation": va, "candidate": cand,
                        "final_test": stats(parts["test"]) if cand else None,
                        "by_session": pv["by_session"], "by_regime": pv["by_regime"],
                        "by_direction": pv["by_direction"]}
            every[key] = rows
            ft = out[key]["final_test"]
            print(f"  {key:62s} train n={tr['closed']:4d} E={tr['expectancy_r']!s:7s} | valid n={va['closed']:4d} "
                  f"E={va['expectancy_r']!s:7s} WR={va['win_rate']}%" +
                  (f"  ** TEST n={ft['closed']} E={ft['expectancy_r']} CI={ft['expectancy_ci95']}" if ft else ""))
    from .statistics import bh_qvalues, robustness
    keys = list(out)
    q_dev = bh_qvalues([stats(by_split(every[k], bounds)["train"] + by_split(every[k], bounds)["validation"])["p_value"]
                        for k in keys])
    cands = [k for k in keys if out[k]["candidate"]]
    q_test = dict(zip(cands, bh_qvalues([out[k]["final_test"]["p_value"] for k in cands])))
    for k, q in zip(keys, q_dev):
        out[k]["train_validation_q"] = q
        if k in q_test:
            out[k]["final_test_robustness"] = rb = robustness(by_split(every[k], bounds)["test"], q=q_test[k])
            print(f"  {k}: {rb['verdict']} ({rb['verdict_reason']}); block CI={rb['expectancy_block_ci95']}")
    wf = walk_forward(every, ind)
    report = {"timeframe": tf, "bars": len(ind),
              "period": [ind["time"].iloc[0].isoformat(), ind["time"].iloc[-1].isoformat()],
              "split": {k: [lo.isoformat(), hi.isoformat()] for k, (lo, hi) in bounds.items()},
              "method": ("each setup traded alone; entry 5 min after the signal candle on M5 candles; stop beyond the "
                         "setup's own anchor (1-3 ATR); target 1:2; spread, slippage, commission; SL+TP same candle = loss"),
              "candidate_rule": f">= {MIN_SELECT_TRADES} trades and positive expectancy on BOTH train and validation",
              "setups": out, "walk_forward": wf,
              "warning": (f"{len(out)} combinations tested: some will look good by chance. Only candidates' final-test "
                          "results count, and only if their 95% range is above zero.")}
    write_json(ROOT / "site" / "data" / f"strategies_{tf}.json", _clean(report))
    c = wf["combined_out_of_sample"]
    print(f"  WF (choose best setup on earlier data, test next block): n={c['closed']} E={c['expectancy_r']} "
          f"CI={c['expectancy_ci95']} p={c['p_value']}")
    for f in wf["folds"]:
        print(f"    fold {f['fold']}: {f['chosen']}  n={f['result']['closed']} E={f['result']['expectancy_r']}")
    return report


def cmd_patterns(s, spec, tf):
    """Each directional pattern as its own trade idea: 1.5 ATR stop, 1:2 target, costs included.
    Context recorded so patterns can be judged in context, not in isolation."""
    df = _need(tf)
    ind = add_regime(add_indicators(df))
    mins = TIMEFRAME_MINUTES[tf]
    rows = []
    for i in range(250, len(ind) - 1):
        w = ind.iloc[i - 200:i + 1]
        last = w.iloc[-1]
        found = [(p.name, p.direction, "candle") for p in detect_patterns(w) if p.direction != "neutral"]
        found += [(c.name, c.direction, "chart") for c in detect_chart_patterns(w, float(last.atr))
                  if c.status == "confirmed"]
        if not found:
            continue
        ema_side = ("bullish" if last.close > last.ema50 > last.ema200 else
                    "bearish" if last.close < last.ema50 < last.ema200 else "sideways")
        t_close = pd.Timestamp(last.time) + pd.Timedelta(minutes=mins)
        after = ind.iloc[i + 1:i + 2 + s.signal_expiry_candles]
        if len(after) < 2:
            break
        for name, direction, kind in found:
            d = "BUY" if direction == "bullish" else "SELL"
            bid = float(last.close)
            plan = plan_trade(d, bid, bid + s.assumed_spread, float(last.atr), spec, s, 10000)
            if plan.status == "INVALID":
                continue
            out = evaluate(d, plan.sl, plan.tp, s.assumed_spread, after, mins, t_close.to_pydatetime(),
                           (t_close + pd.Timedelta(minutes=mins * s.signal_expiry_candles)).to_pydatetime(),
                           (pd.Timestamp(after["time"].iloc[-1]) + pd.Timedelta(minutes=mins)).to_pydatetime())
            if out.outcome == "OPEN":
                continue
            r = net_r(d, plan.entry, out.exit_price, out.exit_kind, plan.sl_distance, s.slippage,
                      s.commission_per_lot, spec.tick_size, spec.tick_value)
            rows.append({"pattern": name, "kind": kind, "direction": d, "outcome": out.outcome, "r_multiple": r,
                         "regime": last["regime"], "with_trend": (ema_side == direction),
                         "time": t_close.isoformat()})
    report = {"timeframe": tf, "bars": len(ind), "period": [df["time"].iloc[0].isoformat(), df["time"].iloc[-1].isoformat()],
              "method": "pattern direction, stop 1.5 ATR, target 1:2, spread+slippage+commission, SL+TP same candle = loss",
              "patterns": {}}
    for name in sorted({r["pattern"] for r in rows}):
        sub = [r for r in rows if r["pattern"] == name]
        report["patterns"][name] = {
            "rule": PATTERN_RULES.get(name) or CHART_RULES.get(name), "kind": sub[0]["kind"],
            "all": stats(sub),
            "with_trend": stats([r for r in sub if r["with_trend"]]),
            "against_trend": stats([r for r in sub if not r["with_trend"]]),
            "by_regime": {g: stats([r for r in sub if r["regime"] == g]) for g in ("trending", "transition", "ranging")},
        }
    write_json(ROOT / "site" / "data" / f"patterns_{tf}.json", _clean(report))
    print(f"{len(rows)} pattern trades on {tf}")
    for name, v in sorted(report["patterns"].items(), key=lambda kv: -(kv[1]["all"]["expectancy_r"] or -9)):
        a = v["all"]
        print(f"  {name:28s} n={a['closed']:5d} WR={a['win_rate']}% E={a['expectancy_r']} CI={a['expectancy_ci95']}")
    return report


def cmd_events(s, tf):
    df = _need(tf)
    events, status = _events_list(s, datetime.now(timezone.utc))
    df = df.set_index("time")
    horizons = [5, 15, 30, 60, 240, 1440]
    rows = []
    for e in events:
        t = pd.Timestamp(e.dt)
        before = df[df.index < t]
        if before.empty or t < df.index[0] or t > df.index[-1]:
            continue
        p0 = float(before["close"].iloc[-1])
        rec = {"time": e.time, "name": e.name, "price_before": round(p0, 2)}
        for h in horizons:
            seg = df[(df.index >= t) & (df.index < t + pd.Timedelta(minutes=h))]
            if seg.empty:
                rec[f"move_{h}m"] = None
                continue
            rec[f"move_{h}m"] = round(float(seg["close"].iloc[-1]) - p0, 2)
            if h == 60:
                rec["range_60m"] = round(float(seg["high"].max() - seg["low"].min()), 2)
        normal = before["high"].iloc[-288:] - before["low"].iloc[-288:]
        rec["normal_bar_range"] = round(float(normal.mean()), 2) if len(normal) else None
        rows.append(rec)
    summary = {}
    for name in sorted({r["name"] for r in rows}):
        sub = [r for r in rows if r["name"] == name]
        summary[name] = {"count": len(sub)}
        for h in horizons:
            mv = [r[f"move_{h}m"] for r in sub if r.get(f"move_{h}m") is not None]
            if mv:
                summary[name][f"{h}m"] = {"avg_abs_move": round(float(np.mean(np.abs(mv))), 2),
                                          "up_pct": round(100 * sum(1 for m in mv if m > 0) / len(mv), 1)}
    report = {"timeframe": tf, "events_found": len(events), "events_with_price_data": len(rows),
              "sources": status, "summary": summary, "events": rows[-200:],
              "note": ("Measured from candle closes; direction varies by expectations, real yields and USD - "
                       "do not read a fixed direction into these numbers. Forecast/consensus values are not "
                       "available from free official sources, so surprises are not computed.")}
    write_json(ROOT / "site" / "data" / "events_research.json", _clean(report))
    print(json.dumps(_clean(summary), indent=1))
    return report


def regime_study(rows: list[dict], bounds: dict, min_trades: int = 30) -> dict:
    """Results per regime and the pre-registered block rule: block a regime only if it lost money on BOTH
    train and validation with >= min_trades each. The final test is then used once to check the rule."""
    from .backtest import by_split
    from .regime import LABELS, aligned
    from .statistics import bh_qvalues, robustness
    parts = by_split(rows, bounds)
    dev = parts["train"] + parts["validation"]
    keys = [k for k in LABELS if any(r["regime"] == k for r in rows)]
    table = {}
    for k in keys:
        sel = lambda rs: [r for r in rs if r["regime"] == k]
        table[k] = {"label": LABELS[k], **{p: stats(sel(parts[p])) for p in ("train", "validation", "test")},
                    "all": stats(sel(rows)), "robustness": robustness(sel(rows), horizon=None)}
    qs = bh_qvalues([table[k]["all"]["p_value"] for k in keys])
    for k, q in zip(keys, qs):
        table[k]["q_value"] = q
    blocked = [k for k in keys if all(table[k][p]["closed"] >= min_trades and (table[k][p]["expectancy_r"] or 0) < 0
                                      for p in ("train", "validation"))]
    align = {}
    for a in ("with", "against", "neutral"):
        sel = [r for r in rows if aligned(r["regime"], r["direction"]) == a]
        align[a] = {p: stats([r for r in by_split(sel, bounds)[p]]) for p in ("train", "validation", "test")}
    test = parts["test"]
    return {"by_regime": table, "alignment": align, "blocked_by_rule": blocked,
            "development": stats(dev),
            "test_without_block": stats(test),
            "test_with_block": stats([r for r in test if r["regime"] not in blocked]),
            "test_with_block_robustness": robustness([r for r in test if r["regime"] not in blocked], horizon=None)}


def cmd_regimes(s, spec, tf):
    """How the live rules and the BUY + no chasing candidate did in each market regime (regime.py)."""
    from .backtest import VARIANTS, split_bounds
    df = _need(tf)
    htf = load_cached(HIGHER_TF[tf])
    events, _ = _events_list(s, datetime.now(timezone.utc))
    fine = load_cached("M5")
    ind, all_bars = precompute_cached(df, tf, htf, keep_all=True)
    bars = [b for b in all_bars if max(b.a.bull_score, b.a.bear_score) >= 3 or b.a.blockers]
    bounds = split_bounds(ind)
    live = simulate(ind, bars, tf, s, spec, events, VARIANTS["default (score>=5, 1:2, HTF filter)"], fine)
    nc = simulate(ind, bars, tf, s, spec, events, VARIANTS["no chasing (<=1.5 ATR from EMA20)"], fine)
    sets = {"Live rules (six votes, score >= 5, HTF filter)": live,
            "BUY + no chasing (research candidate)": [r for r in nc if r["direction"] == "BUY"]}
    counts = {}
    for b in all_bars:
        counts[b.a.regime] = counts.get(b.a.regime, 0) + 1
    report = {"timeframe": tf, "period": [ind["time"].iloc[0].isoformat(), ind["time"].iloc[-1].isoformat()],
              "split": {k: [lo.isoformat(), hi.isoformat()] for k, (lo, hi) in bounds.items()},
              "candles_per_regime": counts,
              "block_rule": ("a regime is blocked only if it lost money on BOTH train and validation with >= 30 trades "
                             "each; the final test is used once to check the rule"),
              "sets": {name: regime_study(rows, bounds) for name, rows in sets.items()}}
    write_json(ROOT / "site" / "data" / f"regimes_{tf}.json", _clean(report))
    total = sum(counts.values()) or 1
    print("Candles per regime: " + ", ".join(f"{k} {100 * v / total:.0f}%" for k, v in sorted(counts.items())))
    for name, st in report["sets"].items():
        print(f"\n{name}")
        for k, v in st["by_regime"].items():
            rb = v["robustness"]
            print(f"  {v['label']:26s} train n={v['train']['closed']:3d} E={v['train']['expectancy_r']!s:7s} | valid n={v['validation']['closed']:3d} "
                  f"E={v['validation']['expectancy_r']!s:7s} | test n={v['test']['closed']:3d} E={v['test']['expectancy_r']!s:7s} | all {rb['verdict']} "
                  f"CI={rb['expectancy_block_ci95']} q={v['q_value']}")
        for a, v in st["alignment"].items():
            print(f"  trade {a:8s} regime trend: " + " | ".join(f"{p} n={v[p]['closed']} E={v[p]['expectancy_r']}" for p in v))
        print(f"  blocked by rule: {st['blocked_by_rule'] or 'none'}")
        w, wo = st["test_with_block"], st["test_without_block"]
        print(f"  final test without block n={wo['closed']} E={wo['expectancy_r']} | with block n={w['closed']} E={w['expectancy_r']} "
              f"-> {st['test_with_block_robustness']['verdict']}")
    return report


def cmd_votes(s, spec, tf):
    """Are the six votes independent evidence? Overlap between votes, and each vote's value measured by
    removing it (>= 4 of the other 5). Pre-registered rule: a vote is called redundant only if removing it is
    better on BOTH train and validation with >= 30 trades each; the final test is then checked once."""
    from .backtest import MIN_SELECT_TRADES, by_split, split_bounds
    from .statistics import bh_qvalues, robustness
    from .votes import NAMES, VOTES, drop_one_setup, matrix, overlap
    df = _need(tf)
    htf = load_cached(HIGHER_TF[tf])
    events, _ = _events_list(s, datetime.now(timezone.utc))
    fine = load_cached("M5")
    ind, all_bars = precompute_cached(df, tf, htf, keep_all=True)
    bounds = split_bounds(ind)
    ov_all = overlap(matrix(b.a for b in all_bars))
    ov_setups = overlap(matrix(b.a for b in all_bars if max(b.a.bull_score, b.a.bear_score) >= 4))
    ctx = [None] * len(ind)
    runs = {"all six (>= 5 of 6, live rule)": (None, 5)}
    runs.update({f"without {NAMES[v]} (>= 4 of 5)": (v, 4) for v in VOTES})
    table, every = {}, {}
    for name, (drop, need) in runs.items():
        rows = simulate(ind, all_bars, tf, s, spec, events, {}, fine, setup=drop_one_setup(drop, need), ctx=ctx)
        parts = by_split(rows, bounds)
        every[name] = rows
        table[name] = {"dropped": drop, **{k: stats(parts[k]) for k in ("train", "validation", "test")},
                       "all": stats(rows)}
    base = table["all six (>= 5 of 6, live rule)"]
    names = list(table)
    qs = bh_qvalues([table[k]["all"]["p_value"] for k in names])
    redundant = []
    for k, q in zip(names, qs):
        table[k]["q_value"] = q
        if table[k]["dropped"] and all(
                table[k][p]["closed"] >= MIN_SELECT_TRADES and (table[k][p]["expectancy_r"] or -9) > (base[p]["expectancy_r"] or -9)
                for p in ("train", "validation")):
            redundant.append(table[k]["dropped"])
            table[k]["test_robustness"] = robustness(by_split(every[k], bounds)["test"], horizon=None)
    report = {"timeframe": tf, "period": [ind["time"].iloc[0].isoformat(), ind["time"].iloc[-1].isoformat()],
              "split": {k: [lo.isoformat(), hi.isoformat()] for k, (lo, hi) in bounds.items()},
              "names": NAMES,
              "overlap_all_candles": ov_all, "overlap_setups_4plus": ov_setups,
              "rule": ("a vote is redundant only if removing it (>= 4 of the other 5) gives higher expectancy than the "
                       "live rule on BOTH train and validation with >= 30 trades each; the final test is then checked once"),
              "drop_one": table, "redundant_by_rule": redundant}
    write_json(ROOT / "site" / "data" / f"votes_{tf}.json", _clean(report))
    for label, ov in (("all candles", ov_all), ("setups with 4+ votes", ov_setups)):
        print(f"\nOverlap ({label}, {ov['rows']} candle-sides): effective independent votes = {ov.get('effective_independent_votes')} of 6")
        print("  how often each vote is on: " + ", ".join(f"{v} {100 * f:.0f}%" for v, f in ov["frequency"].items()))
        for pr in ov["strongest_pairs"]:
            print(f"  {pr['a']:10s} + {pr['b']:10s} phi={pr['phi']:+.2f}  P({pr['b']}|{pr['a']})={ov['p_b_given_a'][pr['a']][pr['b']]}")
    print("\nDrop one vote:")
    for k, v in table.items():
        print(f"  {k:58s} train n={v['train']['closed']:3d} E={v['train']['expectancy_r']!s:7s} | valid n={v['validation']['closed']:3d} "
              f"E={v['validation']['expectancy_r']!s:7s} | test n={v['test']['closed']:3d} E={v['test']['expectancy_r']!s:7s} | all n={v['all']['closed']} "
              f"E={v['all']['expectancy_r']} {v['all']['verdict']} q={v['q_value']}")
    print(f"Redundant by the rule: {redundant or 'none'}")
    for k, v in table.items():
        if "test_robustness" in v:
            print(f"  {k}: final test {v['test_robustness']['verdict']} CI={v['test_robustness']['expectancy_block_ci95']}")
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["history", "compare", "strategies", "regimes", "votes", "patterns", "events"])
    p.add_argument("--tf", default="M15")
    p.add_argument("--bars", type=int, default=20000)
    p.add_argument("--demo", action="store_true", help="synthetic data (pipeline test only)")
    args = p.parse_args(argv)
    load_env()
    s = load_settings()
    if args.demo:
        s.data_source = "demo"
    source = build_source(s, secret)
    tf = args.tf.upper()
    if args.command == "history":
        source.connect()
        cmd_history(source, s, tf, args.bars)
        if tf in HIGHER_TF:
            cmd_history(source, s, HIGHER_TF[tf], max(1000, args.bars // (TIMEFRAME_MINUTES[HIGHER_TF[tf]] // TIMEFRAME_MINUTES[tf])))
        return
    spec = source.symbol_spec()
    {"compare": lambda: cmd_compare(s, spec, tf), "strategies": lambda: cmd_strategies(s, spec, tf), "regimes": lambda: cmd_regimes(s, spec, tf), "votes": lambda: cmd_votes(s, spec, tf),
     "patterns": lambda: cmd_patterns(s, spec, tf),
     "events": lambda: cmd_events(s, tf)}[args.command]()


if __name__ == "__main__":
    main()
