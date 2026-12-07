"""Market data sources.

- TwelveDataSource: free XAU/USD spot candles over HTTPS (works on GitHub's servers). Default.
- MT5Source:        MetaTrader 5 terminal (Windows only; read-only - never sends orders).
- DemoSource:       synthetic prices for offline testing. NOT real market data.

All candles: columns time (UTC, candle OPEN time), open, high, low, close, volume, spread (points).
The newest row may still be forming; callers decide what is closed using the time (see closed_only).
"""
from __future__ import annotations

import json
import logging
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from .config import TIMEFRAME_MINUTES

log = logging.getLogger(__name__)


@dataclass
class SymbolSpec:
    name: str
    digits: int
    point: float
    tick_size: float
    tick_value: float      # account-currency value of one tick move for 1.0 lot
    contract_size: float
    volume_min: float
    volume_max: float
    volume_step: float
    stops_level: int       # minimum SL distance in points
    spread_points: int


@dataclass
class Tick:
    bid: float
    ask: float
    time: datetime  # UTC time of the price

    @property
    def spread(self) -> float:
        return self.ask - self.bid


class DataSourceError(RuntimeError):
    pass


def _in_weekend_close(ts: pd.Series) -> pd.Series:
    """True when a UTC time falls in gold's weekend close: Fri 17:00 -> Sun 18:00 New York time."""
    et = ts.dt.tz_convert("America/New_York")
    wd, h = et.dt.day_of_week, et.dt.hour
    return ((wd == 4) & (h >= 17)) | (wd == 5) | ((wd == 6) & (h < 18))


def clean_candles(df: pd.DataFrame, timeframe: str) -> tuple[pd.DataFrame, dict]:
    """Drops bars that cannot be real trading: entirely inside the weekend close (some feeds publish flat
    weekend bars), non-positive or impossible OHLC, duplicate times. Returns (clean df, counts removed)."""
    if df.empty:
        return df, {}
    df = df.sort_values("time").drop_duplicates("time", keep="last")
    last_minute = df["time"] + pd.Timedelta(minutes=TIMEFRAME_MINUTES[timeframe] - 1)
    weekend = _in_weekend_close(df["time"]) & _in_weekend_close(last_minute)
    hi_ok = df["high"] >= df[["open", "close"]].max(axis=1) - 1e-9
    lo_ok = df["low"] <= df[["open", "close"]].min(axis=1) + 1e-9
    bad = ~(hi_ok & lo_ok & (df[["open", "high", "low", "close"]] > 0).all(axis=1))
    removed = {"weekend": int(weekend.sum()), "invalid_ohlc": int((bad & ~weekend).sum())}
    return df[~weekend & ~bad].reset_index(drop=True), removed


def closed_only(df: pd.DataFrame, timeframe: str, now: datetime) -> pd.DataFrame:
    """Rows whose candle has fully closed at `now` (prevents look-ahead / repainting)."""
    end = df["time"] + pd.Timedelta(minutes=TIMEFRAME_MINUTES[timeframe])
    return df[end <= pd.Timestamp(now)].reset_index(drop=True)


def spec_from_settings(s) -> SymbolSpec:
    point = 10 ** -s.digits
    return SymbolSpec(name=s.symbol, digits=s.digits, point=point, tick_size=s.tick_size,
                      tick_value=s.tick_value, contract_size=s.contract_size, volume_min=s.volume_min,
                      volume_max=s.volume_max, volume_step=s.volume_step, stops_level=0,
                      spread_points=int(round(s.assumed_spread / point)))


# --------------------------------------------------------------------------------------------
class TwelveDataSource:
    URL = "https://api.twelvedata.com/time_series"
    INTERVAL = {"M5": "5min", "M15": "15min", "M30": "30min", "H1": "1h", "H4": "4h", "D1": "1day"}

    def __init__(self, settings, api_key: str | None):
        self.settings = settings
        self.api_key = api_key
        self._cache: dict[tuple, tuple[float, pd.DataFrame]] = {}
        self.requests_made = 0

    def connect(self) -> bool:
        if not self.api_key:
            raise DataSourceError("TWELVEDATA_API_KEY is not set (free key: https://twelvedata.com/apikey)")
        return True

    def shutdown(self) -> None:
        pass

    def is_connected(self) -> bool:
        return bool(self.api_key)

    def _get(self, params: dict) -> dict:
        query = urllib.parse.urlencode({**params, "apikey": self.api_key})
        attempts = 3
        for attempt in range(attempts):
            last = attempt == attempts - 1
            try:
                with urllib.request.urlopen(f"{self.URL}?{query}", timeout=30) as resp:
                    body = json.loads(resp.read())
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and not last:  # per-minute credit limit (free plan: 8/min): wait it out
                    time.sleep(61)
                    continue
                raise DataSourceError(f"Twelve Data request failed: HTTP {exc.code}") from None
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                if last:
                    raise DataSourceError(f"Twelve Data request failed: {type(exc).__name__}") from None
                time.sleep(3)
                continue
            self.requests_made += 1
            if body.get("status") == "error":
                if body.get("code") == 429 and not last:
                    time.sleep(61)
                    continue
                raise DataSourceError(f"Twelve Data error {body.get('code')}: {body.get('message')}")
            return body
        raise DataSourceError("Twelve Data request failed")

    def candles(self, timeframe: str, count: int, end_date: str | None = None) -> pd.DataFrame:
        key = (timeframe, count, end_date)
        if key in self._cache and time.time() - self._cache[key][0] < 30:
            return self._cache[key][1]
        params = {"symbol": self.settings.symbol, "interval": self.INTERVAL[timeframe],
                  "outputsize": min(count, 5000), "timezone": "UTC", "order": "asc"}
        if end_date:
            params["end_date"] = end_date
        values = self._get(params).get("values") or []
        if not values:
            raise DataSourceError(f"Twelve Data returned no {timeframe} candles")
        df = pd.DataFrame(values)
        df["time"] = pd.to_datetime(df["datetime"], utc=True)
        for c in ("open", "high", "low", "close"):
            df[c] = df[c].astype(float)
        df["volume"] = df["volume"].astype(float) if "volume" in df else 0.0
        df["spread"] = int(round(self.settings.assumed_spread / 10 ** -self.settings.digits))
        df = df[["time", "open", "high", "low", "close", "volume", "spread"]]
        self.last_raw_count, self.last_raw_first = len(df), df["time"].min()  # for paging (before cleaning)
        df, removed = clean_candles(df, timeframe)
        self.last_removed = removed
        if df.empty:
            raise DataSourceError(f"Twelve Data returned no usable {timeframe} candles")
        self._cache[key] = (time.time(), df)
        return df

    def tick(self) -> Tick:
        """Latest price = close of the newest eval-timeframe candle (saves an API credit)."""
        df = self.candles(self.settings.eval_timeframe, self.settings.candles)
        last = df.iloc[-1]
        bid = float(last["close"])
        # The newest candle's close is as recent as the candle itself (open time + up to 1 bar).
        t = (pd.Timestamp(last["time"]) + pd.Timedelta(minutes=TIMEFRAME_MINUTES[self.settings.eval_timeframe])).to_pydatetime()
        return Tick(bid=bid, ask=round(bid + self.settings.assumed_spread, self.settings.digits),
                    time=min(t, datetime.now(timezone.utc)))

    def symbol_spec(self) -> SymbolSpec:
        return spec_from_settings(self.settings)

    def account_balance(self) -> float | None:
        return None


# --------------------------------------------------------------------------------------------
class ItickSource:
    """Backup price source: iTick free plan (https://itick.org, personal use, 5 requests/minute).

    Spot gold is XAUUSD in region GB on the forex endpoints. iTick has no 4-hour candles, so H4 is built
    from H1 candles (aligned to 00:00 UTC). Used only when Twelve Data fails; never mixed within a run."""
    URL = "https://api-free.itick.org/forex/kline"   # free-plan address; paid plans use api.itick.org
    KTYPE = {"M1": 1, "M5": 2, "M15": 3, "M30": 4, "H1": 5, "D1": 8}
    PER_MINUTE = 5
    PAGE = 500           # the free plan returns at most 500 candles per request (tested Dec 2026)
    MAX_PAGES = 4

    def __init__(self, settings, token: str | None):
        self.settings = settings
        self.token = token
        self._cache: dict[str, pd.DataFrame] = {}
        self._calls: list[float] = []
        self.requests_made = 0

    def connect(self) -> bool:
        if not self.token:
            raise DataSourceError("ITICK_API_KEY is not set")
        return True

    def shutdown(self) -> None:
        pass

    def is_connected(self) -> bool:
        return bool(self.token)

    def _throttle(self) -> None:
        now = time.time()
        self._calls = [c for c in self._calls if now - c < 60]
        if len(self._calls) >= self.PER_MINUTE:
            time.sleep(max(0.0, 61 - (now - self._calls[0])))
        self._calls.append(time.time())

    def _get(self, params: dict) -> list:
        query = urllib.parse.urlencode(params)
        for attempt in range(2):
            self._throttle()
            req = urllib.request.Request(f"{self.URL}?{query}",
                                         headers={"accept": "application/json", "token": self.token})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    body = json.loads(resp.read())
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt == 0:
                    time.sleep(61)
                    continue
                if exc.code == 401:
                    raise DataSourceError("iTick key rejected - the free plan may have expired "
                                          "(renew it in the iTick dashboard)") from None
                raise DataSourceError(f"iTick request failed: HTTP {exc.code}") from None
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                if attempt == 0:
                    time.sleep(3)
                    continue
                raise DataSourceError(f"iTick request failed: {type(exc).__name__}") from None
            self.requests_made += 1
            if not isinstance(body, dict) or body.get("code") != 0:
                if isinstance(body, dict) and "Invalid API key" in str(body.get("message", "")):
                    raise DataSourceError("iTick key rejected - the free plan may have expired (renew it in the iTick dashboard)")
                msg = body.get("msg") if isinstance(body, dict) else "unexpected reply"
                raise DataSourceError(f"iTick error: {msg}")
            return body.get("data") or []
        raise DataSourceError("iTick request failed")

    def _kline(self, ktype: int, count: int) -> pd.DataFrame:
        rows, end = [], None
        for _ in range(self.MAX_PAGES):
            params = {"region": "GB", "code": "XAUUSD", "kType": ktype, "limit": str(min(self.PAGE, count))}
            if end is not None:
                params["et"] = end
            page = self._get(params)
            if not page:
                break
            rows += page
            first = min(int(r["t"]) for r in page)
            if len({int(r["t"]) for r in rows}) >= count or (end is not None and first >= end):
                break
            end = first - 1
        if not rows:
            raise DataSourceError("iTick returned no candles")
        df = pd.DataFrame(rows).drop_duplicates("t")
        df["time"] = pd.to_datetime(df["t"].astype("int64"), unit="ms", utc=True)
        df = df.rename(columns={"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"})
        for c in ("open", "high", "low", "close"):
            df[c] = df[c].astype(float)
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0) if "volume" in df else 0.0
        df["spread"] = int(round(self.settings.assumed_spread / 10 ** -self.settings.digits))
        return df[["time", "open", "high", "low", "close", "volume", "spread"]].sort_values("time").tail(count) \
            .reset_index(drop=True)

    def candles(self, timeframe: str, count: int, end_date: str | None = None) -> pd.DataFrame:
        if end_date:
            raise DataSourceError("iTick backup does not support historical paging by date")
        if timeframe in self._cache:
            return self._cache[timeframe].tail(count).reset_index(drop=True)
        if timeframe in ("H1", "H4"):
            # one H1 download (4x the count) serves both H1 and the H4 candles built from it
            if "_h1raw" not in self._cache:
                self._cache["_h1raw"] = self._kline(self.KTYPE["H1"], count * 4)
            h1 = self._cache["_h1raw"]
        if timeframe == "H4":
            df = (h1.set_index("time").resample("4h", origin="epoch", label="left", closed="left")
                  .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum", "spread": "last"})
                  .dropna(subset=["open"]).reset_index())
        elif timeframe == "H1":
            df = h1
        elif timeframe in self.KTYPE:
            df = self._kline(self.KTYPE[timeframe], count)
        else:
            raise DataSourceError(f"iTick backup has no {timeframe} candles")
        df, removed = clean_candles(df, timeframe)
        if df.empty:
            raise DataSourceError(f"iTick returned no usable {timeframe} candles")
        self._cache[timeframe] = df
        return df.tail(count).reset_index(drop=True)

    def tick(self) -> Tick:
        """Latest price = close of the newest eval-timeframe candle (no extra request)."""
        df = self.candles(self.settings.eval_timeframe, self.settings.candles)
        last = df.iloc[-1]
        bid = float(last["close"])
        t = (pd.Timestamp(last["time"]) + pd.Timedelta(minutes=TIMEFRAME_MINUTES[self.settings.eval_timeframe])).to_pydatetime()
        return Tick(bid=bid, ask=round(bid + self.settings.assumed_spread, self.settings.digits),
                    time=min(t, datetime.now(timezone.utc)))

    def symbol_spec(self) -> SymbolSpec:
        return spec_from_settings(self.settings)

    def account_balance(self) -> float | None:
        return None


# --------------------------------------------------------------------------------------------
class MT5Source:
    """Read-only MetaTrader 5 access (Windows). Never calls order_send."""

    def __init__(self, settings, login=None, password=None, server=None, path=None):
        import MetaTrader5 as mt5  # lazy: not installed on Linux / GitHub
        self.mt5, self.settings = mt5, settings
        self.symbol = settings.symbol.replace("/", "")
        self._login, self._password, self._server, self._path = login, password, server, path
        self._offset_hours = 0.0
        self._tf = {"M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15, "M30": mt5.TIMEFRAME_M30,
                    "H1": mt5.TIMEFRAME_H1, "H4": mt5.TIMEFRAME_H4, "D1": mt5.TIMEFRAME_D1}

    def connect(self) -> bool:
        kwargs = {"timeout": 60000}
        if self._path:
            kwargs["path"] = self._path
        if self._login:
            kwargs.update(login=int(self._login), password=self._password or "", server=self._server or "")
        if not self.mt5.initialize(**kwargs):
            raise DataSourceError(f"MT5 initialize failed: {self.mt5.last_error()}")
        if not self.mt5.symbol_select(self.symbol, True):
            raise DataSourceError(f"Symbol {self.symbol} not found at this broker")
        return True

    def shutdown(self) -> None:
        self.mt5.shutdown()

    def is_connected(self) -> bool:
        info = self.mt5.terminal_info()
        return bool(info and info.connected)  # connected to the broker, not just the terminal alive

    def tick(self) -> Tick:
        t = self.mt5.symbol_info_tick(self.symbol)
        if t is None or t.bid <= 0:
            raise DataSourceError(f"No price for {self.symbol}: {self.mt5.last_error()}")
        diff_h = (t.time - time.time()) / 3600  # broker server time = UTC + N hours
        if abs(diff_h - round(diff_h)) < 0.05 and -12 <= round(diff_h) <= 14:
            self._offset_hours = float(round(diff_h))
        ts = datetime.fromtimestamp(t.time - self._offset_hours * 3600, tz=timezone.utc)
        return Tick(bid=t.bid, ask=t.ask, time=ts)

    def candles(self, timeframe: str, count: int, end_date: str | None = None) -> pd.DataFrame:
        rates = self.mt5.copy_rates_from_pos(self.symbol, self._tf[timeframe], 0, count)
        if rates is None or len(rates) == 0:
            raise DataSourceError(f"No {timeframe} candles: {self.mt5.last_error()}")
        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"] - self._offset_hours * 3600, unit="s", utc=True)
        df = df.rename(columns={"tick_volume": "volume"})
        return df[["time", "open", "high", "low", "close", "volume", "spread"]]

    def symbol_spec(self) -> SymbolSpec:
        i = self.mt5.symbol_info(self.symbol)
        return SymbolSpec(name=i.name, digits=i.digits, point=i.point, tick_size=i.trade_tick_size,
                          tick_value=i.trade_tick_value_loss or i.trade_tick_value,
                          contract_size=i.trade_contract_size, volume_min=i.volume_min,
                          volume_max=i.volume_max, volume_step=i.volume_step,
                          stops_level=i.trade_stops_level, spread_points=i.spread)

    def account_balance(self) -> float | None:
        a = self.mt5.account_info()
        return float(a.balance) if a else None


# --------------------------------------------------------------------------------------------
class DemoSource:
    """Synthetic XAU/USD-like prices (deterministic). For tests and offline previews only."""

    ORIGIN = datetime(2026, 1, 1, tzinfo=timezone.utc)
    BASE_MIN = 5

    def __init__(self, settings=None, seed: int = 7, start_price: float = 4000.0):
        self.settings = settings
        self.seed, self.start_price = seed, start_price
        self.spread_points = 25
        self._cache_key = None
        self._base: pd.DataFrame | None = None
        self.now: datetime | None = None  # tests can freeze time

    def connect(self) -> bool:
        return True

    def shutdown(self) -> None:
        pass

    def is_connected(self) -> bool:
        return True

    def _now(self) -> datetime:
        return self.now or datetime.now(timezone.utc)

    def _base_candles(self, now: datetime) -> pd.DataFrame:
        n = int((now - self.ORIGIN).total_seconds() // (self.BASE_MIN * 60)) + 1
        if self._cache_key == n and self._base is not None:
            return self._base
        rng = np.random.default_rng(self.seed)
        regime_len = 400
        drift = np.repeat(rng.normal(0, 0.00004, size=n // regime_len + 2), regime_len)[:n]
        vol = 0.0007 * np.exp(np.convolve(rng.normal(0, 0.25, n), np.ones(50) / 50, mode="same") * 3)
        cum = np.cumsum(drift + vol * rng.standard_normal(n))
        slow = pd.Series(cum).rolling(8640, min_periods=1).mean().to_numpy()
        close = self.start_price * np.exp(cum - slow)
        open_ = np.concatenate([[self.start_price], close[:-1]])
        wick = np.abs(rng.normal(0, 1, (2, n))) * vol * close * 0.6
        times = pd.date_range(self.ORIGIN, periods=n, freq=f"{self.BASE_MIN}min", tz="UTC")
        self._base = pd.DataFrame({
            "time": times, "open": open_.round(2), "high": (np.maximum(open_, close) + wick[0]).round(2),
            "low": (np.minimum(open_, close) - wick[1]).round(2), "close": close.round(2),
            "volume": rng.integers(200, 3000, n).astype(float), "spread": self.spread_points,
        })
        self._cache_key = n
        return self._base

    def candles(self, timeframe: str, count: int, end_date: str | None = None) -> pd.DataFrame:
        base = self._base_candles(self._now())
        minutes = TIMEFRAME_MINUTES[timeframe]
        if minutes == self.BASE_MIN:
            df = base
        else:
            df = (base.set_index("time").resample(f"{minutes}min", origin=self.ORIGIN)
                  .agg({"open": "first", "high": "max", "low": "min", "close": "last",
                        "volume": "sum", "spread": "last"}).dropna().reset_index())
        return df.tail(count).reset_index(drop=True)

    def tick(self) -> Tick:
        now = self._now()
        last = self._base_candles(now).iloc[-1]
        wobble = math.sin(now.timestamp() / 7) * 0.4
        bid = round(float(last["close"]) + wobble, 2)
        return Tick(bid=bid, ask=round(bid + self.spread_points * 0.01, 2), time=now)

    def symbol_spec(self) -> SymbolSpec:
        if self.settings is not None:
            return spec_from_settings(self.settings)
        return SymbolSpec(name="XAU/USD", digits=2, point=0.01, tick_size=0.01, tick_value=1.0,
                          contract_size=100, volume_min=0.01, volume_max=100, volume_step=0.01,
                          stops_level=0, spread_points=self.spread_points)

    def account_balance(self) -> float | None:
        return None


def build_backup(settings, secret):
    """Second price source used only when the main one fails (None = no backup configured)."""
    if settings.data_source == "twelvedata" and settings.backup_source == "itick" and secret("ITICK_API_KEY"):
        return ItickSource(settings, secret("ITICK_API_KEY"))
    return None


def build_source(settings, secret):
    if settings.data_source == "twelvedata":
        return TwelveDataSource(settings, secret("TWELVEDATA_API_KEY"))
    if settings.data_source == "mt5":
        return MT5Source(settings, secret("MT5_LOGIN"), secret("MT5_PASSWORD"), secret("MT5_SERVER"),
                         secret("MT5_PATH"))
    return DemoSource(settings)
