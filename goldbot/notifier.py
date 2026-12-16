"""Telegram notifications. Sends synchronously (the cloud job exits right after a run, so a
background thread could be killed before the message leaves). Falls back to logging only."""
from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, token: str | None, chat_id: str | None):
        self.token, self.chat_id = token, chat_id
        self.sent: list[str] = []  # for tests / run summary

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def send(self, text: str) -> bool:
        self.sent.append(text)
        log.info("ALERT: %s", text.replace("\n", " | "))
        if not self.enabled:
            return False
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        data = urllib.parse.urlencode({"chat_id": self.chat_id, "text": text,
                                       "disable_web_page_preview": "true"}).encode()
        try:
            with urllib.request.urlopen(url, data=data, timeout=15) as resp:
                ok = json.loads(resp.read()).get("ok", False)
                if not ok:
                    log.warning("Telegram rejected the message")
                return ok
        except Exception as exc:  # never let notifications break the bot; never log the token
            log.warning("Telegram send failed: %s", type(exc).__name__)
            return False


def format_signal(symbol: str, analysis: dict, plan: dict, final_action: str, site_url: str | None,
                  checks: list[dict] | None = None) -> str:
    d = plan["direction"]
    tf = analysis["timeframe"]
    head = f"{'🟢' if d == 'BUY' else '🔴'} {d} SIGNAL" if final_action in ("BUY", "SELL") else f"⚪ NO TRADE ({d} setup)"
    status = ("READY FOR MANUAL REVIEW" if final_action in ("BUY", "SELL") else
              "RISK LIMIT EXCEEDED" if plan.get("status") == "NO_TRADE_RISK_LIMIT" else "NO TRADE")
    lines = [head, f"Status: {status}",
             f"{symbol} {tf} · score {analysis['score']}/6 · {analysis['htf']} {analysis['htf_trend']}"]
    ri = analysis.get("regime_info") or {}
    if ri.get("label"):
        lines.append(f"Market: {ri['label']}" + (f", {ri['volatility']} volatility" if ri.get("volatility") not in (None, "unknown") else ""))
    lines += [f"Entry {plan['entry']:.2f}"]
    if plan.get("entry_limit"):
        lines.append(f"Don't enter {'above' if d == 'BUY' else 'below'} {plan['entry_limit']:.2f} (too late after that)")
    lines += [f"Stop loss {plan['sl']:.2f} ({plan['sl_basis']})",
              f"Take profit {plan['tp']:.2f}", f"R:R 1:{plan['reward_risk']:g} (after costs 1:{plan['net_reward_risk']:g})"]
    if plan["status"] == "OK":
        lines.append(f"Lots {plan['lots']:g} · risk ${plan['potential_loss']:.2f} · target ${plan['potential_profit']:.2f}")
    else:
        lines.append(plan["status_text"])
        if plan["status"] == "NO_TRADE_RISK_LIMIT":
            lines.append(f"Smallest lot would risk ${plan['min_lot_risk']:.2f} (limit ${plan['risk_amount']:.2f})")
    if plan.get("candidate"):
        lines.append("⭐ Matches the best research candidate (BUY + no chasing): +0.44R per trade in 2020-2026 "
                     "research, not proven yet")
    if checks and final_action in ("BUY", "SELL"):
        lines += ["", "Before entering, check in MT5:", *[f"☐ {c['detail']}" for c in checks]]
    reasons = analysis["bull_reasons"] if d == "BUY" else analysis["bear_reasons"]
    lines += ["", *[f"• {r}" for r in reasons]]
    if analysis.get("invalidation"):
        lines.append("Invalid if: " + "; ".join(analysis["invalidation"][:2]))
    if site_url:
        lines.append(site_url)
    lines.append("Signals only – an alert is not an instruction to enter. You decide every trade.")
    return "\n".join(lines)
