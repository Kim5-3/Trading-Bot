"""Settings (config.yaml) and secrets (environment / .env). Settings are validated on load."""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field, fields
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

TIMEFRAME_MINUTES = {"M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
# Higher timeframe used to confirm direction for each setup timeframe.
HIGHER_TF = {"M5": "M30", "M15": "H1", "M30": "H4", "H1": "H4", "H4": "D1"}
# Trading sessions by UTC hour of the signal candle's close (see db.session_of).
SESSIONS = ("Asia", "London", "London/NY overlap", "New York")


@dataclass
class Settings:
    # ---- market data
    symbol: str = "XAU/USD"
    data_source: str = "twelvedata"     # "twelvedata" (free key), "mt5" (Windows only) or "demo"
    publish_account_details: bool = False   # False = balance, lots and $ amounts stay out of the public site data
    backup_source: str = "itick"        # used only if Twelve Data fails and ITICK_API_KEY is set; "none" = off
    backup_max_price_gap_pct: float = 3.0   # reject backup prices this far from the last good price
    timeframes: list[str] = field(default_factory=lambda: ["M15", "H1"])
    primary_timeframe: str = "M15"
    eval_timeframe: str = "M5"          # finer candles used to judge SL/TP hits after entry
    candles: int = 1000                 # per request; >= 600 so EMA200 is settled
    max_signal_delay_minutes: int = 20  # only signal on a candle that closed this recently
    stale_after_minutes: int = 20       # newest price older than this (market open) = stale

    # ---- contract (used when the data source has no broker spec; values from MetaQuotes-Demo XAUUSD)
    contract_size: float = 100.0
    volume_min: float = 0.01
    volume_step: float = 0.01
    volume_max: float = 100.0
    tick_size: float = 0.01
    tick_value: float = 1.0             # USD per tick per 1.0 lot
    digits: int = 2
    assumed_spread: float = 0.25        # USD; free feeds have no broker spread
    commission_per_lot: float = 0.0     # USD round-trip per 1.0 lot
    slippage: float = 0.10              # USD per fill, added to entry and SL exits
    leverage: float = 100.0

    # ---- signal
    min_score: int = 5                  # of 6 -> BUY/SELL
    watch_score: int = 4                # -> WAIT (moderate setup)
    require_htf_agreement: bool = True  # never signal against the higher timeframe
    abnormal_range_atr: float = 3.0     # signal candle range > this x ATR -> no signal
    # Quality filters (off by default; switch on only what the Research backtest supports on unseen data)
    sessions: list[str] = field(default_factory=lambda: list(SESSIONS))  # sessions allowed to signal (UTC)
    min_adx: float = 0.0                # trend strength required (ADX); 0 = off
    max_extension_atr: float = 0.0      # skip if price is more than this x ATR from EMA20 (chasing); 0 = off
    block_regimes: list[str] = field(default_factory=list)  # regimes (goldbot/regime.py) that block signals
    require_trend_vote: bool = False    # the EMA20>50>200 trend vote must be one of the votes

    # ---- forward test: setups tracked live WITHOUT alerts, to check research candidates on new data
    track_setups: list[str] = field(default_factory=lambda: ["Volatility squeeze breakout", "Six-vote BUY (no chasing)"])
    track_timeframes: list[str] = field(default_factory=lambda: ["H1"])
    track_require_htf: bool = True      # same as the researched candidate (HTF filter on)

    # ---- risk
    account_balance: float = 26.0
    risk_percent: float = 0.5
    reward_risk: float = 2.0
    sl_atr_multiplier: float = 1.5      # used when no usable swing point
    sl_min_atr: float = 1.0
    sl_max_atr: float = 3.0
    max_spread_fraction_of_sl: float = 0.25
    max_margin_fraction: float = 0.5    # margin for the suggested lots must be <= this x balance
    daily_max_loss_percent: float = 2.0
    weekly_max_loss_percent: float = 5.0  # pause new signals for the rest of the week (Monday 00:00 UTC start)
    max_signals_per_day: int = 6
    max_consecutive_losses: int = 4     # pause new tradable signals for the rest of the UTC day
    signal_expiry_candles: int = 48     # in setup-timeframe candles
    max_entry_chase_r: float = 0.3      # skip entering once price ran this share of the stop past the entry
    max_price_discrepancy: float = 1.0  # USD: MT5 price further than this from the bot's price = don't enter
    weekend_block_minutes: int = 120    # no new trades this long before the Friday close (gap risk); 0 = off
    rollover_block_minutes: int = 30    # no new trades this long before/after the daily 17:00 NY break; 0 = off

    # ---- news / events
    event_block_before_minutes: int = 30
    event_block_after_minutes: int = 30
    event_warn_minutes: int = 60

    # ---- reminders: dates when a plan, key or token runs out ({name, date: YYYY-MM-DD, note})
    expiry_reminders: list[dict] = field(default_factory=list)

    # ---- notifications
    notify_buy: bool = True
    notify_sell: bool = True
    notify_no_trade: bool = False       # setups blocked by risk/event limits
    notify_outcomes: bool = True
    notify_invalidated: bool = True
    notify_too_late: bool = True        # one alert when an active signal's price runs past its entry limit
    notify_forward_status: bool = True  # alert when a forward test's (or the live rules') status changes
    notify_events: bool = True
    notify_protection: bool = True      # alert when the account protection state changes
    notify_reminders: bool = True       # alerts 30, 7 and 1 days before an expiry_reminders date and when news dates run out
    notify_volatility: bool = True
    notify_data_problems: bool = True
    notify_daily_summary: bool = True
    daily_summary_hour_utc: int = 21
    notify_weekly_report: bool = True   # Sunday report: last week, forward test, next week's news
    weekly_report_hour_utc: int = 20    # sent at the first run on Sunday at/after this hour (UTC)

    # ---- local preview server
    host: str = "127.0.0.1"
    port: int = 8000
    poll_seconds: int = 60

    def to_dict(self) -> dict:
        return asdict(self)


RANGES = {
    "candles": (300, 5000), "max_signal_delay_minutes": (1, 240), "stale_after_minutes": (5, 1440),
    "contract_size": (0.001, 1e7), "volume_min": (1e-4, 1e4), "volume_step": (1e-4, 1e4),
    "volume_max": (1e-4, 1e6), "tick_size": (1e-6, 100), "tick_value": (1e-6, 1e6), "digits": (0, 6),
    "assumed_spread": (0, 50), "commission_per_lot": (0, 1000), "slippage": (0, 50), "leverage": (1, 5000),
    "min_score": (1, 6), "watch_score": (0, 6), "abnormal_range_atr": (1, 20),
    "min_adx": (0, 100), "max_extension_atr": (0, 20),
    "account_balance": (0.01, 1e9), "risk_percent": (0.01, 5.0), "reward_risk": (0.5, 10.0),
    "sl_atr_multiplier": (0.3, 10.0), "sl_min_atr": (0.1, 10), "sl_max_atr": (0.5, 20),
    "max_spread_fraction_of_sl": (0.01, 1.0), "max_margin_fraction": (0.01, 1.0),
    "daily_max_loss_percent": (0.1, 50.0), "weekly_max_loss_percent": (0.1, 100.0), "max_signals_per_day": (1, 100), "max_consecutive_losses": (1, 50),
    "signal_expiry_candles": (1, 1000), "max_entry_chase_r": (0.05, 1.0), "max_price_discrepancy": (0.05, 50), "weekend_block_minutes": (0, 1440), "rollover_block_minutes": (0, 240), "event_block_before_minutes": (0, 720),
    "event_block_after_minutes": (0, 720), "event_warn_minutes": (0, 1440),
    "daily_summary_hour_utc": (0, 23), "weekly_report_hour_utc": (0, 23), "port": (1, 65535), "poll_seconds": (5, 3600),
}


def validate(s: Settings) -> None:
    for key, (lo, hi) in RANGES.items():
        v = getattr(s, key)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
            raise ValueError(f"config: '{key}' must be a number between {lo} and {hi} (got {v!r})")
    for tf in [*s.timeframes, s.primary_timeframe, s.eval_timeframe]:
        if tf not in TIMEFRAME_MINUTES:
            raise ValueError(f"config: unknown timeframe {tf!r}; use {list(TIMEFRAME_MINUTES)}")
    for tf in s.timeframes:
        if tf not in HIGHER_TF:
            raise ValueError(f"config: {tf} has no higher timeframe; setup timeframes must be M5..H4")
        if TIMEFRAME_MINUTES[s.eval_timeframe] > TIMEFRAME_MINUTES[tf]:
            raise ValueError("config: eval_timeframe must not be larger than any setup timeframe")
    if s.primary_timeframe not in s.timeframes:
        raise ValueError("config: primary_timeframe must be one of timeframes")
    from .setups import SETUPS  # local import: setups imports this module
    unknown = [x for x in s.track_setups if x not in SETUPS]
    if unknown:
        raise ValueError(f"config: unknown track_setups {unknown}; choose from {list(SETUPS)}")
    for tf in s.track_timeframes:
        if tf not in HIGHER_TF or TIMEFRAME_MINUTES[tf] > 60:
            raise ValueError("config: track_timeframes must be M5, M15, M30 or H1")
    from .regime import LABELS as REGIMES
    if any(x not in REGIMES or x == "unknown" for x in s.block_regimes):
        raise ValueError(f"config: block_regimes must be from {[k for k in REGIMES if k != 'unknown']}")
    if not s.sessions or any(x not in SESSIONS for x in s.sessions):
        raise ValueError(f"config: sessions must be a non-empty list from {list(SESSIONS)}")
    if s.watch_score > s.min_score:
        raise ValueError("config: watch_score cannot be above min_score")
    if s.weekly_max_loss_percent < s.daily_max_loss_percent:
        raise ValueError("config: weekly_max_loss_percent cannot be below daily_max_loss_percent")
    if not isinstance(s.expiry_reminders, list):
        raise ValueError("config: expiry_reminders must be a list of {name, date} entries")
    for r in s.expiry_reminders:
        if not isinstance(r, dict) or not str(r.get("name") or "").strip():
            raise ValueError("config: each expiry_reminders entry needs a name and a date (YYYY-MM-DD)")
        try:
            date.fromisoformat(str(r.get("date")))
        except ValueError:
            raise ValueError(f"config: expiry_reminders '{r['name']}' date must be YYYY-MM-DD (got {r.get('date')!r})") from None
    if s.sl_min_atr > s.sl_max_atr:
        raise ValueError("config: sl_min_atr cannot be above sl_max_atr")
    if s.data_source not in ("twelvedata", "mt5", "demo"):
        raise ValueError("config: data_source must be twelvedata, mt5 or demo")
    if s.backup_source not in ("itick", "none"):
        raise ValueError("config: backup_source must be itick or none")
    if not 0.1 <= s.backup_max_price_gap_pct <= 50:
        raise ValueError("config: backup_max_price_gap_pct must be between 0.1 and 50")


def load_settings(path: Path | None = None) -> Settings:
    path = path or ROOT / "config.yaml"
    s = Settings()
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        known = {f.name for f in fields(Settings)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Unknown keys in {path.name}: {sorted(unknown)}")
        for k, v in data.items():
            setattr(s, k, v)
    s.timeframes = [str(t).upper() for t in s.timeframes]
    s.primary_timeframe = str(s.primary_timeframe).upper()
    s.eval_timeframe = str(s.eval_timeframe).upper()
    s.track_timeframes = [str(t).upper() for t in s.track_timeframes]
    validate(s)
    return s


def load_env(path: Path | None = None) -> None:
    """Minimal .env loader: KEY=VALUE lines; real environment variables win."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def secret(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, default)
    return value if value else default
