"""Broker validation: does your broker's gold match what the bot assumes?

Two checks, the same rules as the app's Broker check (More tab, saved only on the phone):
  1. Symbol specification: contract size, smallest lot, lot step, typical spread, minimum stop distance.
  2. Price offset: your broker's mid price minus the bot's data-feed mid price, sampled several times. A
     consistent offset means the signal levels must be shifted by it before you use them in MT5.

Optional, Windows only, READ-ONLY (MetaTrader 5 terminal installed and logged in):
    python -m goldbot.broker --symbol XAUUSD --samples 10 --every 60
It only reads symbol details and prices. It never places, changes or closes orders.
Writes research/broker_check.json (local, not published).
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime, timezone

STANDARD_CONTRACT = 100.0     # oz per lot assumed by the research and the bot
MIN_SAMPLES = 5               # price samples before judging an offset


def _item(check, state, detail):
    return {"check": check, "state": state, "detail": detail}


def validate_spec(spec: dict, s) -> list[dict]:
    """spec keys: contract_size, volume_min, volume_step, spread (typical, in $), stops_level_usd (optional)."""
    out = []
    cs = float(spec.get("contract_size") or 0)
    if cs <= 0:
        out.append(_item("Contract size", "fail", "Missing - copy it from MT5 (Specification → Contract size)"))
    elif abs(cs - STANDARD_CONTRACT) < 1e-9:
        out.append(_item("Contract size", "ok", "100 oz per lot, as the bot assumes"))
    else:
        out.append(_item("Contract size", "warn", f"{cs:g} oz per lot (bot assumes 100) - lot sizes must be scaled by "
                                                 f"{STANDARD_CONTRACT / cs:g}; the app's calculator does this"))
    vmin, step = float(spec.get("volume_min") or 0), float(spec.get("volume_step") or 0)
    if vmin <= 0 or step <= 0:
        out.append(_item("Lot sizes", "fail", "Missing smallest lot or lot step"))
    else:
        oz = vmin * (cs or STANDARD_CONTRACT)
        out.append(_item("Lot sizes", "ok" if oz <= 1.0 + 1e-9 else "warn",
                         f"smallest trade {vmin:g} lot = {oz:g} oz, step {step:g}" +
                         ("" if oz <= 1.0 + 1e-9 else " - bigger than the 1 oz (0.01 lot) the risk rules assume")))
    sp = spec.get("spread")
    if sp is None or float(sp) < 0:
        out.append(_item("Spread", "fail", "Missing typical spread"))
    else:
        sp = float(sp)
        ratio = sp / s.assumed_spread if s.assumed_spread > 0 else float("inf")
        state = "ok" if ratio <= 1.2 else "warn" if ratio <= 2.0 else "fail"
        out.append(_item("Spread", state, f"typical {sp:.2f} vs {s.assumed_spread:.2f} in the research ("
                                          f"{ratio:.1f}x)" + ("" if state == "ok" else
                                          " - results will be worse than the backtest; see Results → If costs are higher")))
    lvl = spec.get("stops_level_usd")
    if lvl is not None and float(lvl) > 0:
        out.append(_item("Minimum stop distance", "ok" if float(lvl) <= 2.0 else "warn",
                         f"${float(lvl):.2f} - H1 stops are usually $10+ away, so this rarely matters"
                         if float(lvl) <= 2.0 else f"${float(lvl):.2f} - close stops may be rejected by the broker"))
    return out


def offset_stats(diffs: list[float], threshold: float) -> dict:
    """diffs = broker mid - bot mid for each sample. 'consistent' when the median is beyond the threshold and
    the typical scatter (interquartile range) is smaller than the median itself."""
    n = len(diffs)
    if n == 0:
        return {"n": 0, "median": None, "iqr": None, "state": "info", "consistent": False,
                "detail": f"No price samples yet - take {MIN_SAMPLES}"}
    med = statistics.median(diffs)
    q = statistics.quantiles(diffs, n=4) if n >= 2 else [diffs[0]] * 3
    iqr = q[2] - q[0]
    if n < MIN_SAMPLES:
        return {"n": n, "median": round(med, 2), "iqr": round(iqr, 2), "state": "info", "consistent": False,
                "detail": f"{n} of {MIN_SAMPLES} samples - keep comparing"}
    consistent = abs(med) > threshold and iqr < abs(med)
    if consistent:
        detail = (f"Your broker is consistently {abs(med):.2f} {'higher' if med > 0 else 'lower'} than the bot's data. "
                  f"Shift entry, stop and target by {med:+.2f} in MT5")
    elif abs(med) > threshold:
        detail = f"Average gap {med:+.2f} but it varies a lot ({iqr:.2f}) - take more samples right after a bot run"
    else:
        detail = f"Prices agree within {threshold:g} (average gap {med:+.2f})"
    return {"n": n, "median": round(med, 2), "iqr": round(iqr, 2), "consistent": consistent,
            "state": "warn" if abs(med) > threshold else "ok", "detail": detail}


def run(mt5_source, reference, s, samples: int = 10, every: float = 60.0, sleep=time.sleep) -> dict:
    """READ-ONLY comparison: MT5 symbol spec + simultaneous prices from MT5 and the bot's data source."""
    sp = mt5_source.symbol_spec()
    spec = {"name": sp.name, "contract_size": sp.contract_size, "volume_min": sp.volume_min, "volume_step": sp.volume_step,
            "spread": round((sp.spread_points or 0) * sp.point, 2), "stops_level_usd": round(sp.stops_level * sp.point, 2)}
    diffs, rows = [], []
    for k in range(samples):
        a, b = mt5_source.tick(), reference.tick()
        d = (a.bid + a.ask) / 2 - (b.bid + b.ask) / 2
        diffs.append(d)
        rows.append({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "broker_bid": a.bid,
                     "broker_ask": a.ask, "bot_bid": b.bid, "bot_price_time": b.time.isoformat(), "diff": round(d, 2)})
        if k < samples - 1:
            sleep(every)
    return {"symbol": spec, "checks": validate_spec(spec, s),
            "offset": offset_stats(diffs, s.max_price_discrepancy), "samples": rows,
            "note": "Read-only: symbol details and prices only. No orders were sent."}


def main(argv=None):
    from .config import ROOT, load_env, load_settings, secret
    from .datasource import MT5Source, build_source
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--symbol", default=None, help="broker symbol name, e.g. XAUUSD, GOLD, XAUUSD.m")
    p.add_argument("--samples", type=int, default=10)
    p.add_argument("--every", type=float, default=60.0, help="seconds between samples")
    args = p.parse_args(argv)
    load_env()
    s = load_settings()
    if args.symbol:
        s.symbol = args.symbol
    mt5 = MT5Source(s, secret("MT5_LOGIN"), secret("MT5_PASSWORD"), secret("MT5_SERVER"), secret("MT5_PATH"))
    if s.data_source == "mt5":
        s.data_source = "twelvedata"
    ref = build_source(s, secret)            # the bot's normal data source (Twelve Data)
    mt5.connect()
    ref.connect()
    try:
        rep = run(mt5, ref, s, args.samples, args.every)
    finally:
        mt5.shutdown()
    out = ROOT / "research" / "broker_check.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, indent=1), encoding="utf-8")
    for c in rep["checks"] + [{"check": "Price offset", **rep["offset"]}]:
        print(f"[{c['state']:4s}] {c['check']}: {c['detail']}")
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
