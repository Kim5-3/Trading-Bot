"""One analysis run: data -> analysis (with higher timeframe) -> risk -> record/alert ->
evaluate open signals -> write the JSON files the iPhone app reads.

Designed to run as a short job (GitHub Actions every ~15 min) or in a local loop. All state lives
in SQLite, so runs are independent and restarts are safe.
"""
from __future__ import annotations

import json
import os
import logging
import math
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import events as ev
from .config import HIGHER_TF, TIMEFRAME_MINUTES, Settings
from .datasource import DataSourceError, closed_only
from .db import Database, session_of
from .evaluator import evaluate
from .indicators import MIN_BARS, add_indicators
from .notifier import Notifier, format_signal
from .performance import performance, stats
from .statistics import robustness
from . import checklist, diary, promotion, protection, quality, reminders
from .markethours import market_state  # noqa: F401  (re-exported for callers and tests)
from .risk import (NO_TRADE_COUNT, NO_TRADE_DAILY, NO_TRADE_EVENT, NO_TRADE_RISK, NO_TRADE_STREAK, NO_TRADE_WEEKLY, OK, entry_check, net_r,
                   plan_trade, time_block)
from .setups import SETUPS, add_context, no_chasing_buy
from .signals import analyze, htf_trend, quality_filters

log = logging.getLogger(__name__)



APP_VERSION = "2026.12.11"   # bump when the published data format or app behaviour changes

# Backtest reference for the forward test (final unseen test, Aug 2025 - Dec 2026). Used only to compare.
TRACK_REFERENCE = {"Volatility squeeze breakout": 0.19, "Six-vote BUY (no chasing)": 0.26}
TRACK_TARGET = 100   # closed trades before judging
LIVE_REFERENCE = 0.10  # live six-vote rules, H1 2020-2026 backtest (336 trades, docs/research/2026-12-12-robustness.md)
LIVE_NAME = "Live six-vote rules"


def forward_verdict(st: dict, reference: float | None) -> str:
    """Plain-language progress line for a forward-tested setup. Never claims an edge without evidence."""
    n = st.get("closed") or 0
    if n >= TRACK_TARGET:
        head = f"{TRACK_TARGET} reached - time to decide (keep, switch alerts on, or drop)"
    elif n < 30:
        return f"too early to judge ({n}/{TRACK_TARGET} closed)"
    else:
        head = f"{n}/{TRACK_TARGET} closed"
    exp, ci = st.get("expectancy_r"), st.get("expectancy_ci95")
    if exp is None:
        return head
    if ci and ci[1] < 0:
        return f"{head}; losing - the whole 95% range is below zero, likely no edge"
    if ci and ci[0] > 0:
        return f"{head}; positive and the 95% range is above zero"
    if exp < 0:
        return f"{head}; below the backtest - negative so far"
    if reference is not None and exp < reference / 2:
        return f"{head}; positive but well below the backtest (+{reference:.2f}R)"
    return f"{head}; on track with the backtest" + (f" (+{reference:.2f}R)" if reference is not None else "")


def progress_bar(n: int, total: int = TRACK_TARGET, width: int = 10) -> str:
    filled = min(width, int(width * n / total)) if total else 0
    return "▓" * filled + "░" * (width - filled) + f" {min(n, total)}/{total}"


class MemoryLog(logging.Handler):
    """Keeps recent log lines for the app's System log screen."""

    def __init__(self, size=200):
        super().__init__(logging.INFO)
        self.lines: deque = deque(maxlen=size)

    def emit(self, record):
        self.lines.append({"time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="seconds"),
                           "level": record.levelname, "msg": record.getMessage()})


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if math.isnan(o) else float(o)
    if isinstance(o, (datetime, pd.Timestamp)):
        return o.isoformat()
    return str(o)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, default=_json_default, allow_nan=False, indent=1), encoding="utf-8")
    tmp.replace(path)


# Fields that reveal the account balance (directly or as balance x risk%). The GitHub Pages site is public, so
# they are removed from published JSON unless publish_account_details is true. Telegram (private) keeps them.
PRIVATE_FIELDS = frozenset({"balance", "account_balance", "risk_amount", "lots", "potential_loss",
                            "potential_profit", "min_lot_risk", "min_lot_margin", "pnl"})


def _short_time(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime("%a %d %b %H:%M")


def _private(o):
    """Copy of `o` without PRIVATE_FIELDS at any depth."""
    if isinstance(o, dict):
        return {k: _private(v) for k, v in o.items() if k not in PRIVATE_FIELDS}
    if isinstance(o, list):
        return [_private(v) for v in o]
    return o


def _clean(o):
    """Replace NaN/inf so the JSON is valid for the browser."""
    if isinstance(o, float):
        return None if not math.isfinite(o) else o
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


class Engine:
    def __init__(self, settings: Settings, source, db: Database, notifier: Notifier, site_dir: Path,
                 events_file: Path, site_url: str | None = None, memlog: MemoryLog | None = None, backups: bool = True,
                 backup_source=None):
        self.s, self.source, self.db, self.notifier = settings, source, db, notifier
        self.backup_source = backup_source
        self.site_dir, self.events_file, self.site_url = Path(site_dir), Path(events_file), site_url
        self.memlog = memlog
        self.backups = backups
        self.data_dir = self.site_dir / "data"

    # ================================================================ public
    def run_once(self, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        s = self.s
        status: dict = {"updated_at": now.isoformat(timespec="seconds"), "symbol": s.symbol,
                        "data_source": s.data_source, "primary_timeframe": s.primary_timeframe,
                        "mode": "signals-only", "errors": [], "timeframes": {}}
        if self.notifier.enabled and self.db.alert_once("telegram:connected"):
            self.notifier.send(f"✅ Gold bot connected. You will get {s.symbol} alerts here: new signals, take profit / "
                               f"stop loss, news warnings, data problems and a daily summary. Signals only - "
                               f"you place trades yourself.")
        events, ev_status = self._events(now, status)
        self._last_events = events
        risk_ev = ev.event_risk(events, now, s.event_block_before_minutes, s.event_block_after_minutes,
                                s.event_warn_minutes)
        status["events"] = {
            "blocking": risk_ev.blocking.__dict__ if risk_ev.blocking else None,
            "warning": risk_ev.warning.__dict__ if risk_ev.warning else None,
            "upcoming": [e.__dict__ for e in risk_ev.upcoming], "sources": ev_status,
            "window": {"before": s.event_block_before_minutes, "after": s.event_block_after_minutes}}
        status["events"]["coverage"] = ev.coverage(events, now)
        for e in status["events"]["upcoming"]:
            e["category"] = ev.category_of(e["name"])
        self._calendar_reminders(status["events"]["coverage"])
        status["reminders"] = reminders.status(s.expiry_reminders, now)
        self._expiry_reminders(status["reminders"])
        if risk_ev.warning and s.notify_events and self.db.alert_once(f"event:{risk_ev.warning.time}:{risk_ev.warning.name}"):
            mins = int((risk_ev.warning.dt - now).total_seconds() // 60)
            self.notifier.send(f"📅 {risk_ev.warning.name} in {mins} min ({risk_ev.warning.dt:%H:%M} UTC).\n"
                               f"New signals pause {s.event_block_before_minutes} min before until "
                               f"{s.event_block_after_minutes} min after.")

        market = market_state(now)
        status["market"] = {"state": market, "message": {"closed": "Market closed (weekend)",
                                                         "break": "Daily trading break",
                                                         "open": "Market open"}[market]}
        if market == "closed":
            status["market"]["message"] += " – no data requests until it reopens"
            self._finish(now, status)
            return status

        try:
            try:
                self._analyse(now, status, risk_ev, self.source)
            except DataSourceError as exc:
                if self.backup_source is None:
                    raise
                # Main source failed: redo the whole analysis on the backup (prices are never mixed in one run)
                log.warning("Main data source failed (%s) - using the backup source", exc)
                status["timeframes"] = {}
                status["data_backup"] = f"Main price source failed ({exc}); this run used the backup source."
                try:
                    self._analyse(now, status, risk_ev, self.backup_source, backup=True)
                except DataSourceError as exc2:
                    status.pop("data_backup", None)
                    raise DataSourceError(f"{exc} - backup also failed: {exc2}") from None
        except DataSourceError as exc:
            log.error("Data error: %s", exc)
            status["errors"].append(str(exc))
            status["market"].update(state="error", message=str(exc))
            self._data_problem(str(exc), now)
        self._finish(now, status)
        return status

    # ================================================================ steps
    def _events(self, now, status):
        try:
            return ev.refresh(self.data_dir / "events_cache.json", self.events_file, now)
        except Exception as exc:
            log.warning("Event calendar error: %s", exc)
            status["errors"].append(f"Event calendar: {exc}")
            return [], [f"Event calendar error: {exc}"]

    def _calendar_reminders(self, cover):
        """One Telegram message per news kind whose typed-in dates run out within 30 days (or already ran out)."""
        if not self.s.notify_reminders:
            return
        for c in cover:
            if c["state"] == "ok" or not self.db.alert_once(f"coverage:{c['category']}:{c['last']}"):
                continue
            if c["last"] is None or c["days_left"] < 0:
                head = f"📅 The news calendar has no future {c['label']} dates."
            else:
                head = (f"📅 The news calendar's {c['label']} dates run out on {c['last'][:10]} "
                        f"(in {c['days_left']} days).")
            how = ("The Fed page is downloaded automatically - check the Calendar tab for errors."
                   if c["category"] == "FOMC" else "Copy the next dates from the official schedule into events.yaml:")
            self.notifier.send(f"{head}\nWithout them the bot can't pause signals around this news.\n{how} {c['official']}")

    def _expiry_reminders(self, items):
        if not self.s.notify_reminders:
            return
        for r in items:
            point = reminders.step(r["days_left"])
            if point and self.db.alert_once(f"expiry:{r['name']}:{r['date']}:{point}"):
                self.notifier.send(reminders.message(r))

    def _protection(self, now, status):
        """Account protection state (goldbot/protection.py); Telegram alert when it changes."""
        s = self.s
        price = (status.get("price") or {}).get("ask") or (self.db.get("last_good_price") or {}).get("bid")
        res = protection.assess(s, protection.losses(self._closed_ok(), now), price=price)
        prev = self.db.get("protection")
        prev_state = prev.get("state") if prev else None
        if prev_state != res["state"]:
            self.db.put("protection", {"state": res["state"], "since": now.isoformat(timespec="seconds")})
            if s.notify_protection and (prev_state is not None or res["state"] != protection.NORMAL):
                icon = "🛡️" if protection.worse(prev_state, res["state"]) else "✅"
                change = f"{prev_state} → {res['state']}" if prev_state else res["state"]
                self.notifier.send(f"{icon} Account protection: {change}\n{res['reason']}")
            prev = {"since": now.isoformat(timespec="seconds")}
        res["since"] = prev.get("since")
        status["protection"] = res

    def _analyse(self, now, status, risk_ev, source, backup: bool = False):
        s = self.s
        source.connect()
        spec = source.symbol_spec()
        balance = s.account_balance
        candles: dict[str, pd.DataFrame] = {}

        def get(tf):
            if tf not in candles:
                candles[tf] = source.candles(tf, s.candles)
            return candles[tf]

        eval_df = get(s.eval_timeframe)
        tick = source.tick()
        last_good = self.db.get("last_good_price")
        if backup and last_good:
            gap = abs(tick.bid - last_good["bid"]) / last_good["bid"] * 100
            if gap > s.backup_max_price_gap_pct:
                raise DataSourceError(f"Backup price {tick.bid:.2f} is {gap:.1f}% away from the last good price "
                                      f"{last_good['bid']:.2f} - not used")
        if not backup:
            self.db.put("last_good_price", {"bid": tick.bid, "time": tick.time.isoformat(timespec="seconds")})
        status["data_source"] = (type(source).__name__.replace("Source", "") + " (backup)") if backup else s.data_source
        age_min = (now - tick.time).total_seconds() / 60
        stale = market_state(now) == "open" and age_min > s.stale_after_minutes
        status["price"] = {"bid": tick.bid, "ask": tick.ask, "spread": round(tick.spread, spec.digits),
                           "time": tick.time.isoformat(timespec="seconds"), "age_minutes": round(age_min, 1)}
        if stale:
            status["market"].update(state="stale", message=f"Latest price is {age_min:.0f} min old")
            self._data_problem(f"Market data is {age_min:.0f} minutes old", now)
        else:
            self.db.put("data_problem", None)

        block = self._account_block(now, risk_ev)
        status["account"] = {"balance": balance, "currency": "USD", "risk_percent": s.risk_percent,
                             "risk_amount": round(balance * s.risk_percent / 100, 2), "block": block,
                             "min_lot": spec.volume_min, "lot_step": spec.volume_step, "contract_size": spec.contract_size,
                             "leverage": s.leverage}

        for tf in s.timeframes:
            try:
                status["timeframes"][tf] = self._timeframe(tf, get, tick, spec, balance, block, stale, now)
            except DataSourceError:
                raise
            except Exception as exc:  # one bad timeframe must not stop the others
                log.exception("Analysis failed for %s", tf)
                status["timeframes"][tf] = {"error": f"{type(exc).__name__}: {exc}"}
                status["errors"].append(f"{tf}: {exc}")

        for tf in s.track_timeframes:
            try:
                self._track(tf, get, tick, spec, now, risk_ev)
            except DataSourceError:
                raise
            except Exception as exc:  # the forward test must never break live signals
                log.exception("Tracking failed for %s", tf)
                status["errors"].append(f"Tracking {tf}: {exc}")

        self._evaluate_open(eval_df, get, now)
        status["data_quality"] = {tf: quality.check(df, tf, now) for tf, df in candles.items()}
        status["data_warnings"] = [w for q in status["data_quality"].values() for w in q["warnings"]]
        by_size = sorted(candles, key=lambda tf: TIMEFRAME_MINUTES[tf])
        for lo_tf, hi_tf in zip(by_size, by_size[1:]):   # e.g. M5 -> H1 -> H4
            status["data_warnings"] += quality.cross_check(candles[lo_tf], lo_tf, candles[hi_tf], hi_tf, now)
        status["data_warnings"] += quality.quote_check(tick.bid, eval_df, s.eval_timeframe, now)
        status["data_notes"] = [x for q in status["data_quality"].values() for x in q.get("notes", [])]
        for w in status["data_warnings"]:
            log.warning("Data quality: %s", w)
        self._active_signals(status, tick, stale, now, risk_ev, block)
        self._evaluate_tracked(eval_df, get, now)
        status["requests_used"] = getattr(source, "requests_made", None)

    def _active_signals(self, status, tick, stale, now, risk_ev=None, block=None):
        """For each open signal: the execution checklist and final status (goldbot/checklist.py).
        A signal is never an instruction to enter - the best status is READY FOR MANUAL REVIEW."""
        s = self.s
        news = risk_ev.blocking.name if risk_ev is not None and risk_ev.blocking else None
        timing = time_block(now, s)
        account = block if block in (NO_TRADE_DAILY, NO_TRADE_WEEKLY, NO_TRADE_STREAK) else None
        for tf in s.timeframes:
            box = status["timeframes"].get(tf)
            if box is None or "error" in box:
                continue
            # tradable signals, plus setups blocked only by the account size when those alerts are on
            allowed = {OK, NO_TRADE_RISK} if s.notify_no_trade else {OK}
            live = [o for o in self.db.open_signals(tf) if o["risk_status"] in allowed]
            if not live:
                box["execution"] = {"status": checklist.NO_TRADE, "headline": "No active signal on this timeframe.",
                                    "can_review": False, "items": [], "expires_at": None}
                continue
            sig = live[-1]
            chk = entry_check(sig["direction"], sig["entry"], sig["sl"], sig["tp"], tick.bid, tick.ask,
                              s.max_entry_chase_r)
            regime = ((box.get("analysis") or {}).get("regime_info") or {}).get("label")
            ex = checklist.evaluate(sig, chk, s, now, stale=stale, data_warnings=(status.get("data_quality", {}).get(tf) or {}).get("warnings"), news=news, timing=timing,
                                    account_block=account, spread=tick.spread, regime=regime)
            box["execution"] = ex
            box["active_signal"] = {k: sig[k] for k in ("id", "direction", "entry", "sl", "tp", "lots", "created_at",
                                                        "expires_at")}
            box["active_signal"].update(chk, checked_at=now.isoformat(timespec="seconds"), stale=stale,
                                        status=ex["status"])
            if (ex["status"] == checklist.TOO_LATE and not stale and chk["moved_r"] is not None
                    and chk["moved_r"] > s.max_entry_chase_r
                    and s.notify_too_late and self.db.alert_once(f"late:{sig['id']}")):
                self.notifier.send(f"⏱ ENTRY TOO LATE · {sig['direction']} {tf} signal #{sig['id']}: price {chk['price']:.2f} is past "
                                   f"the entry limit {chk['entry_limit']:.2f}. If you are not in yet, don't chase it - "
                                   f"entering now gives only 1:{chk['rr_now']:g}. If you are in, keep your SL/TP.")

    def _account_block(self, now, risk_ev) -> str | None:
        s = self.s
        if risk_ev.blocking:
            return NO_TRADE_EVENT
        timing = time_block(now, s)
        if timing:
            return timing
        day = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        today = self.db.query("created_at >= ?", (day,))
        if len([r for r in today if r["risk_status"] == OK]) >= s.max_signals_per_day:
            return NO_TRADE_COUNT
        loss = protection.losses(self._closed_ok(), now)
        if loss["day_r"] * s.risk_percent >= s.daily_max_loss_percent:
            return NO_TRADE_DAILY
        if loss["week_r"] * s.risk_percent >= s.weekly_max_loss_percent:
            return NO_TRADE_WEEKLY
        if loss["streak"] >= s.max_consecutive_losses and loss["streak_today"]:
            return NO_TRADE_STREAK
        return None

    def _closed_ok(self) -> list[dict]:
        """Closed signals that were within the risk limits (the trades you could take), oldest first."""
        return self.db.query("risk_status='OK' AND outcome IN ('WIN','LOSS','EXPIRED')", order="outcome_time")

    def _timeframe(self, tf, get, tick, spec, balance, block, stale, now) -> dict:
        s = self.s
        closed = closed_only(get(tf), tf, now)
        if len(closed) < MIN_BARS:
            return {"error": f"Need {MIN_BARS} closed {tf} candles, got {len(closed)}"}
        ind = add_indicators(closed)
        htf = HIGHER_TF[tf]
        htf_closed = add_indicators(closed_only(get(htf), htf, now))
        a = analyze(ind, tf, htf_closed, htf, s.min_score, s.watch_score, s.require_htf_agreement,
                    s.abnormal_range_atr)
        close_time = pd.Timestamp(ind["time"].iloc[-1]) + pd.Timedelta(minutes=TIMEFRAME_MINUTES[tf])
        delay = (pd.Timestamp(now) - close_time).total_seconds() / 60
        fresh = delay <= s.max_signal_delay_minutes
        if a.action in ("BUY", "SELL"):
            filtered = quality_filters(a, s, close_time)
            if filtered:  # a qualifying setup that the configured quality filters reject
                a.blockers += filtered
                a.action, a.grade = "WAIT", "moderate"

        if any("Abnormal volatility" in b for b in a.blockers) and s.notify_volatility \
                and self.db.alert_once(f"vol:{tf}:{a.candle_time}"):
            self.notifier.send(f"⚠️ Abnormal volatility on {s.symbol} {tf}: {a.blockers[0]}. Signals paused for this candle.")

        plan, final, reason = None, "WAIT", None
        if a.direction and a.action in ("BUY", "SELL"):
            p = plan_trade(a.action, tick.bid, tick.ask, a.indicators["atr"], spec, s, balance,
                           a.stop_anchor, block if not stale else None)
            plan = p.to_dict()
            plan["candidate"] = no_chasing_buy(a)  # matches the best research candidate (label only)
            # Invalidation must match the stop actually used (structure level only if the stop is built on it)
            other = "bearish" if a.action == "BUY" else "bullish"
            a.invalidation = [f"Stop loss {p.sl:.2f} is hit"]
            if p.sl_basis == "structure" and a.stop_anchor:
                a.invalidation.append(f"Close {'below' if a.action == 'BUY' else 'above'} {a.stop_anchor:.2f} (structure)")
            a.invalidation += [f"{a.htf} trend turns {other}", "An opposite signal appears on this timeframe"]
            if stale:
                final, reason = "NO TRADE", "Market data stale"
            elif p.status != OK:
                final, reason = "NO TRADE", p.status_text
            else:
                final = a.action
            if fresh and not stale:
                self._record(a, plan, final, tick, now)
        elif a.blockers and a.direction and a.score >= s.min_score:
            final, reason = "WAIT", a.blockers[0]
        verdict = diary.classify(a, final, reason, fresh, s.min_score)
        self.db.log_candle({"timeframe": tf, "candle_time": a.candle_time, "checked_at": now.isoformat(timespec="seconds"),
                            **verdict})
        return {"analysis": a.to_dict(), "plan": plan, "final_action": final, "final_reason": reason,
                "fresh": fresh, "delay_minutes": round(delay, 1), "last_closed_candle": close_time.isoformat()}

    def _record(self, a, plan: dict, final: str, tick, now):
        s, tf, d = self.s, a.timeframe, plan["direction"]
        for o in self.db.open_signals(tf):
            if o["direction"] == d:
                return  # one active signal per direction & timeframe
        for o in self.db.open_signals(tf):  # opposite open signal on this timeframe -> invalidated
            if o["direction"] != d and not o["invalidated_at"]:
                self._invalidate(o, "Opposite signal on the same timeframe", now)
        expires = now + timedelta(minutes=TIMEFRAME_MINUTES[tf] * s.signal_expiry_candles)
        row = {
            "created_at": now.isoformat(timespec="seconds"), "symbol": s.symbol, "timeframe": tf,
            "candle_time": a.candle_time, "direction": d, "score": a.score, "grade": a.grade, "trend": a.trend,
            "htf_trend": a.htf_trend, "regime": a.regime, "session": session_of(now), "price": tick.bid,
            "entry": plan["entry"], "sl": plan["sl"], "tp": plan["tp"], "sl_basis": plan["sl_basis"],
            "reward_risk": plan["reward_risk"], "net_reward_risk": plan["net_reward_risk"],
            "spread": plan["spread"], "slippage": plan["slippage"], "commission_per_lot": plan["commission_per_lot"],
            "lots": plan["lots"], "risk_amount": plan["risk_amount"], "potential_loss": plan["potential_loss"],
            "potential_profit": plan["potential_profit"], "min_lot_risk": plan["min_lot_risk"],
            "loss_per_lot": plan["loss_per_lot"], "risk_status": plan["status"],
            "entry_time": now.isoformat(timespec="seconds"), "expires_at": expires.isoformat(timespec="seconds"),
            "indicators": a.indicators, "reasons": a.bull_reasons if d == "BUY" else a.bear_reasons,
            "patterns": a.patterns, "chart_patterns": [c for c in a.chart_patterns if c["status"] == "confirmed"],
            "structure": {k: a.structure.get(k) for k in ("trend", "bos", "choch", "support", "resistance", "breakout",
                                                           "retest", "bounce", "sweep")},
            "invalidation": a.invalidation,
        }
        sid = self.db.insert_signal(row)
        if sid is None:
            return
        log.info("New %s %s signal #%s score=%s status=%s", tf, d, sid, a.score, plan["status"])
        want = (s.notify_buy if d == "BUY" else s.notify_sell) if plan["status"] == OK else s.notify_no_trade
        if want and self.db.alert_once(f"signal:{sid}"):
            checks = checklist.manual_checks(d, tick.ask if d == "BUY" else tick.bid, plan.get("entry_limit"),
                                             plan["sl"], plan["entry"], s)
            self.notifier.send(format_signal(s.symbol, a.to_dict(), plan, final, self.site_url, checks))

    def _invalidate(self, sig: dict, reason: str, now):
        self.db.update_signal(sig["id"], invalidated_at=now.isoformat(timespec="seconds"), invalidated_reason=reason)
        if self.s.notify_invalidated and self.db.alert_once(f"invalid:{sig['id']}"):
            self.notifier.send(f"⚠️ {sig['direction']} {sig['timeframe']} signal #{sig['id']} invalidated: {reason}.\n"
                               f"(Still tracked to SL/TP for statistics.)")

    def _evaluate_open(self, eval_df, get, now):
        s = self.s
        eval_mins = TIMEFRAME_MINUTES[s.eval_timeframe]
        for sig in self.db.open_signals():
            entry_time = datetime.fromisoformat(sig["entry_time"])
            df, mins = eval_df, eval_mins
            if df.empty or pd.Timestamp(df["time"].iloc[0]) > pd.Timestamp(entry_time):
                df, mins = get(sig["timeframe"]), TIMEFRAME_MINUTES[sig["timeframe"]]  # fine data no longer covers it
            out = evaluate(sig["direction"], sig["sl"], sig["tp"], sig["spread"] or 0.0, df, mins, entry_time,
                           datetime.fromisoformat(sig["expires_at"]), now)
            if out.outcome == "OPEN":
                self._check_invalidation(sig, get, now)
                continue
            r = net_r(sig["direction"], sig["entry"], out.exit_price, out.exit_kind, abs(sig["entry"] - sig["sl"]),
                      sig["slippage"] or 0, sig["commission_per_lot"] or 0, self.source.symbol_spec().tick_size,
                      self.source.symbol_spec().tick_value)
            pnl = round(r * (sig["potential_loss"] or 0), 2)
            self.db.update_signal(sig["id"], outcome=out.outcome, outcome_time=out.exit_time,
                                  exit_price=out.exit_price, exit_kind=out.exit_kind, r_multiple=r, pnl=pnl)
            log.info("Signal #%s %s (%+.2fR)", sig["id"], out.outcome, r)
            if s.notify_outcomes and self.db.alert_once(f"outcome:{sig['id']}"):
                what = {"WIN": "✅ TAKE PROFIT reached", "LOSS": "❌ STOP LOSS reached", "EXPIRED": "⌛ expired"}[out.outcome]
                self.notifier.send(f"{what}\n{sig['direction']} {sig['timeframe']} #{sig['id']} · exit ~{out.exit_price:.2f} "
                                   f"({r:+.2f}R after costs)")

    # ================================================================ forward test (no alerts)
    def _track(self, tf, get, tick, spec, now, risk_ev):
        """Records research-candidate setups on the just-closed candle, exactly as researched
        (setups.py rule, HTF filter, no news window, 1:2 target, 1-3 ATR stop). Never alerts."""
        s = self.s
        closed = closed_only(get(tf), tf, now)
        if len(closed) < MIN_BARS:
            return
        close_time = pd.Timestamp(closed["time"].iloc[-1]) + pd.Timedelta(minutes=TIMEFRAME_MINUTES[tf])
        if (pd.Timestamp(now) - close_time).total_seconds() / 60 > s.max_signal_delay_minutes:
            return  # only a candle that just closed (same freshness rule as live signals)
        ind = add_indicators(closed)
        htf = HIGHER_TF[tf]
        a = analyze(ind, tf, add_indicators(closed_only(get(htf), htf, now)), htf, require_htf=False,
                    abnormal_range_atr=s.abnormal_range_atr)
        if any("Abnormal" in b for b in a.blockers) or risk_ev.blocking or time_block(now, s):
            return  # same exclusions as the research: abnormal candle, news window, weekend/rollover
        row = add_context(ind, tf).iloc[-1].to_dict()
        for name in s.track_setups:
            hit = SETUPS[name](a, row)
            if not hit:
                continue
            d, anchor = hit
            against = (d == "BUY" and a.htf_trend == "bearish") or (d == "SELL" and a.htf_trend == "bullish")
            if s.track_require_htf and (against or a.htf_trend == "unknown"):
                continue
            if any(o["direction"] == d for o in self.db.tracked("outcome='OPEN' AND setup=? AND timeframe=?", (name, tf))):
                continue  # one open trade per setup, timeframe and direction (as in the backtest)
            plan = plan_trade(d, tick.bid, tick.ask, float(row["atr"]), spec, s, 10_000.0,
                              anchor if anchor is not None and math.isfinite(anchor) else None)
            if plan.status == "INVALID":
                continue
            expires = now + timedelta(minutes=TIMEFRAME_MINUTES[tf] * s.signal_expiry_candles)
            rid = self.db.insert_tracked({
                "setup": name, "created_at": now.isoformat(timespec="seconds"), "timeframe": tf,
                "candle_time": a.candle_time, "direction": d, "htf_trend": a.htf_trend, "regime": a.regime,
                "session": session_of(now), "entry": plan.entry, "sl": plan.sl, "tp": plan.tp,
                "spread": plan.spread, "slippage": s.slippage, "commission_per_lot": s.commission_per_lot,
                "entry_time": now.isoformat(timespec="seconds"), "expires_at": expires.isoformat(timespec="seconds"),
                "conditions": json.dumps({"rule": (SETUPS[name].__doc__ or "").strip(), "score": max(a.bull_score, a.bear_score),
                                          "votes": a.bull_reasons if d == "BUY" else a.bear_reasons,
                                          "regime": a.regime_info, "session": session_of(now),
                                          "htf_trend": a.htf_trend, "sl_basis": plan.sl_basis,
                                          "atr": round(float(row["atr"]), 2)})})
            if rid:
                log.info("Tracking %s %s %s #%s (forward test, no alert)", name, tf, d, rid)

    def _evaluate_tracked(self, eval_df, get, now):
        spec = self.source.symbol_spec()
        for tr in self.db.tracked("outcome='OPEN'"):
            entry_time = datetime.fromisoformat(tr["entry_time"])
            df, mins = eval_df, TIMEFRAME_MINUTES[self.s.eval_timeframe]
            if df.empty or pd.Timestamp(df["time"].iloc[0]) > pd.Timestamp(entry_time):
                df, mins = get(tr["timeframe"]), TIMEFRAME_MINUTES[tr["timeframe"]]
            out = evaluate(tr["direction"], tr["sl"], tr["tp"], tr["spread"] or 0.0, df, mins, entry_time,
                           datetime.fromisoformat(tr["expires_at"]), now)
            if out.outcome == "OPEN":
                continue
            r = net_r(tr["direction"], tr["entry"], out.exit_price, out.exit_kind, abs(tr["entry"] - tr["sl"]),
                      tr["slippage"] or 0, tr["commission_per_lot"] or 0, spec.tick_size, spec.tick_value)
            self.db.update_tracked(tr["id"], outcome=out.outcome, outcome_time=out.exit_time,
                                   exit_price=out.exit_price, exit_kind=out.exit_kind, r_multiple=r)

    def _check_invalidation(self, sig, get, now):
        if sig["invalidated_at"]:
            return
        htf = HIGHER_TF[sig["timeframe"]]
        trend = htf_trend(add_indicators(closed_only(get(htf), htf, now)))
        against = (sig["direction"] == "BUY" and trend == "bearish") or (sig["direction"] == "SELL" and trend == "bullish")
        if against and sig.get("htf_trend") != trend:  # only a CHANGE after entry invalidates
            self._invalidate(sig, f"{htf} trend turned {trend}", now)

    def _data_problem(self, message: str, now):
        if self.db.get("data_problem"):
            return  # already alerted for this episode
        self.db.put("data_problem", {"since": now.isoformat(), "message": message})
        if self.s.notify_data_problems:
            self.notifier.send(f"⚠️ Gold bot data problem: {message}. No new signals until data is live again.")

    # ================================================================ outputs
    def _finish(self, now, status):
        s = self.s
        rows = self.db.all_signals()
        status["latest_signal"] = rows[-1] if rows else None
        self._protection(now, status)
        status["diary"] = {"day": diary.summary(self.db.candle_log((now - timedelta(days=1)).isoformat()), s.min_score),
                           "week": diary.summary(self.db.candle_log((now - timedelta(days=7)).isoformat()), s.min_score)}
        status["settings"] = {k: getattr(s, k) for k in (
            "timeframes", "min_score", "watch_score", "require_htf_agreement", "account_balance", "risk_percent",
            "reward_risk", "sl_atr_multiplier", "sl_min_atr", "sl_max_atr", "assumed_spread", "slippage",
            "commission_per_lot", "leverage", "max_margin_fraction", "daily_max_loss_percent", "weekly_max_loss_percent", "max_signals_per_day",
            "max_consecutive_losses", "signal_expiry_candles", "max_signal_delay_minutes",
            "event_block_before_minutes", "event_block_after_minutes", "eval_timeframe", "max_price_discrepancy",
            "max_spread_fraction_of_sl", "max_entry_chase_r")}
        status["telegram"] = self.notifier.enabled
        status["version"] = APP_VERSION + "+" + (os.environ.get("GITHUB_SHA") or "local")[:7]
        if not status["errors"] and status["market"]["state"] not in ("error", "stale"):
            self.db.put("last_success", now.isoformat(timespec="seconds"))
        status["last_success_at"] = self.db.get("last_success")
        self._daily_summary(now, rows)
        self._weekly_report(now, rows)
        self._backup(now)
        d = self.data_dir
        pub = (lambda x: x) if s.publish_account_details else _private
        status["account_details_public"] = bool(s.publish_account_details)
        write_json(d / "status.json", _clean(pub(status)))
        write_json(d / "signals.json", _clean(pub(rows[-300:][::-1])))
        write_json(d / "performance.json", _clean(pub(performance(rows))))
        tracked = self.db.tracked()
        promo = self._promotion(now, rows, tracked)
        write_json(d / "tracking.json", _clean(pub({
            "promotion_rules": promotion.__doc__.strip(),
            "live_rules": promo[LIVE_NAME],
            "note": ("Forward test: research candidates recorded live on NEW data, without alerts. Not trade "
                     "signals. Judge only after 100+ closed trades."),
            "setups": {name: {"timeframes": s.track_timeframes, "htf_filter": s.track_require_htf,
                              "rule": (SETUPS[name].__doc__ or "").strip(),
                              "stats": (st := stats([r for r in tracked if r["setup"] == name])),
                              "robustness": robustness([r for r in tracked if r["setup"] == name]),
                              "target": TRACK_TARGET, "reference_r": TRACK_REFERENCE.get(name),
                              "verdict": forward_verdict(st, TRACK_REFERENCE.get(name)),
                              "promotion": promo[name]}
                       for name in s.track_setups},
            "backtest_reference": {"Volatility squeeze breakout": (
                "H1 with HTF filter, final test Aug 2025 - Dec 2026 (unseen): +0.19R per trade, win rate 44%, 95% range -0.09 to +0.48, "
                "91 trades - not statistically proven"),
                "Six-vote BUY (no chasing)": (
                "H1 2020-2026: +0.44R per trade, win rate 53%, 95% range +0.16 to +0.72, 92 trades; final test Aug 2025 - "
                "Dec 2026 +0.26R (17 trades). Chosen after comparing 34 results, so likely optimistic - not proven")},
            "trades": tracked[-200:][::-1]})))
        if self.memlog:
            write_json(d / "log.json", list(self.memlog.lines)[::-1])

    def _promotion(self, now, rows, tracked) -> dict:
        """Promotion / demotion status for each forward test and a health status for the live rules.
        Status changes are stored with their time and alerted once (never switches anything on)."""
        s = self.s
        done = lambda rs: sorted([r for r in rs if r.get("outcome") in ("WIN", "LOSS", "EXPIRED")],
                                 key=lambda r: r.get("outcome_time") or "")
        out = {LIVE_NAME: promotion.assess(done(rows), LIVE_REFERENCE, live=True)}
        for name in s.track_setups:
            out[name] = promotion.assess(done([r for r in tracked if r["setup"] == name]), TRACK_REFERENCE.get(name))
        for name, res in out.items():
            key = f"promotion:{name}"
            prev = self.db.get(key) or {}
            hist = prev.get("history", [])
            if prev.get("status") != res["status"]:
                hist = (hist + [{"time": now.isoformat(timespec="seconds"), "status": res["status"],
                                 "closed": res["closed"]}])[-20:]
                move = promotion.changed(prev.get("status"), res["status"])
                if move and s.notify_forward_status and self.db.alert_once(f"{key}:{res['status']}:{res['closed']}"):
                    arrow = "⬆️" if move == "up" else "⬇️"
                    why = ("; ".join(res["warnings"]) if res["warnings"] else
                           f"{res['gates_passed']}/{res['gates_total']} requirements met")
                    self.notifier.send(f"{arrow} {name}: {prev['status']} → {res['status']} ({res['closed']} closed, {why}).\n"
                                       f"{res['explain']}" + ("\nNothing changes automatically – alerts stay as they are."
                                                              if name != LIVE_NAME else ""))
                self.db.put(key, {"status": res["status"], "history": hist})
            res["history"] = hist
        return out

    def _daily_summary(self, now, rows):
        s = self.s
        today = now.date().isoformat()
        if not s.notify_daily_summary or now.hour < s.daily_summary_hour_utc or self.db.get("summary_date") == today:
            return
        self.db.put("summary_date", today)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        created = [r for r in rows if r["created_at"] >= day]
        closed = [r for r in rows if (r.get("outcome_time") or "") >= day and r["outcome"] != "OPEN"]
        st = stats(closed)
        self.notifier.send(f"📊 Daily summary {today}\nNew signals: {len(created)} "
                           f"({sum(1 for r in created if r['risk_status'] == OK)} within risk)\n"
                           f"Closed: {st['closed']} · wins {st['wins']} · losses {st['losses']} · {st['total_r']:+.2f}R\n"
                           f"Candles today: {diary.summary(self.db.candle_log(day), s.min_score)['headline']}")

    def _weekly_report(self, now, rows):
        """Sunday report (once per week): the last 7 days, all-time record, forward test, next week's news."""
        s = self.s
        if not s.notify_weekly_report or now.weekday() != 6 or now.hour < s.weekly_report_hour_utc:
            return
        week = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
        if self.db.get("weekly_report") == week:
            return
        self.db.put("weekly_report", week)
        since = (now - timedelta(days=7)).isoformat()
        created = [r for r in rows if r["created_at"] >= since]
        closed_week = [r for r in rows if (r.get("outcome_time") or "") >= since and r["outcome"] != "OPEN"]
        wk, allt = stats(closed_week), stats(rows)
        lines = [f"📅 Weekly report – week ending {now:%d %b %Y}",
                 f"Signals this week: {len(created)} ({sum(1 for r in created if r['risk_status'] == OK)} within risk, "
                 f"{sum(1 for r in created if r['risk_status'] != OK)} NO TRADE)",
                 f"Closed this week: {wk['closed']} · wins {wk['wins']} · losses {wk['losses']} · {wk['total_r']:+.2f}R"]
        if allt["closed"]:
            lines.append(f"All-time: {allt['closed']} closed · win rate {allt['win_rate']}% · "
                         f"{allt['expectancy_r']:+.2f}R per trade" + ("" if allt["reliable"] else " (too few to judge)"))
        why = diary.summary(self.db.candle_log(since), s.min_score)
        lines.append(f"Why {'not more' if created else 'no'} signals: {why['headline']}")
        lines += [f"• {_short_time(r['candle_time'])} {r['timeframe']} {r['direction']} {r['score']}/6 – "
                  + (f"missing {r['missing']}" if r["kind"] == "near" and r["missing"] else (r["reason"] or diary.LABELS[r["kind"]]))
                  for r in why["recent"][:3]]
        tracked = self.db.tracked()
        for name in s.track_setups:
            mine = [r for r in tracked if r["setup"] == name]
            ts = stats(mine)
            new = sum(1 for r in mine if r["created_at"] >= since)
            lines.append(f"Forward test – {name}: {progress_bar(ts['closed'])}"
                         + (f" · {ts['expectancy_r']:+.2f}R per trade" if ts["closed"] else "")
                         + f" · {new} new this week")
            pr = promotion.assess(sorted([r for r in mine if r.get("outcome") in ("WIN", "LOSS", "EXPIRED")],
                                         key=lambda r: r.get("outcome_time") or ""), TRACK_REFERENCE.get(name))
            lines.append(f"  Status: {pr['status']} ({pr['gates_passed']}/{pr['gates_total']} requirements) · "
                         f"{forward_verdict(ts, TRACK_REFERENCE.get(name))}")
        nxt = [e for e in getattr(self, "_last_events", [])
               if now <= e.dt <= now + timedelta(days=7) and e.impact == "high"]
        if nxt:
            lines.append("News next week (signals paused around each):")
            lines += [f"• {e.dt:%a %d %b %H:%M} UTC – {e.name}" for e in nxt]
        else:
            lines.append("No high-impact news on the calendar for next week.")
        self.notifier.send("\n".join(lines))

    def _backup(self, now):
        if not self.backups or self.db.path == ":memory:" or self.db.get("backup_date") == now.date().isoformat():
            return
        dest = Path(self.db.path).parent / "backups" / f"goldbot-{now:%Y%m%d}.db"
        self.db.backup(dest)
        for old in sorted(dest.parent.glob("goldbot-*.db"))[:-7]:
            old.unlink()
        self.db.put("backup_date", now.date().isoformat())
