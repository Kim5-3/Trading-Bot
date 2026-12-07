import json
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from goldbot import engine as engine_mod
from goldbot.backtest import precompute, simulate
from goldbot.datasource import DemoSource, TwelveDataSource, closed_only
from goldbot.db import Database
from goldbot.engine import Engine, market_state
from goldbot.notifier import Notifier
from tests.helpers import settings

WED = datetime(2026, 11, 25, 14, 3, tzinfo=timezone.utc)   # market open (Wednesday)


def make(tmp_path, now=WED, **kw):
    s = settings(**kw)
    src = DemoSource(s)
    src.now = now
    db = Database(tmp_path / "data" / "t.db")
    n = Notifier(None, None)
    (tmp_path / "events.yaml").write_text("[]", encoding="utf-8")
    eng = Engine(s, src, db, n, site_dir=tmp_path, events_file=tmp_path / "events.yaml")
    return s, src, db, n, eng


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def fail(url):
        raise OSError("network disabled in tests")
    monkeypatch.setattr(engine_mod.ev, "_fetch", fail)


def test_market_state():
    assert market_state(WED) == "open"
    assert market_state(datetime(2026, 11, 28, 12, tzinfo=timezone.utc)) == "closed"    # Saturday
    # New York time, so the UTC hours move with daylight saving (EST in November: UTC-5)
    assert market_state(datetime(2026, 11, 29, 22, 30, tzinfo=timezone.utc)) == "closed"  # Sun 17:30 ET
    assert market_state(datetime(2026, 11, 29, 23, 30, tzinfo=timezone.utc)) == "open"    # Sun 18:30 ET
    assert market_state(datetime(2026, 11, 25, 22, 30, tzinfo=timezone.utc)) == "break"   # Wed 17:30 ET
    assert market_state(datetime(2026, 7, 22, 21, 30, tzinfo=timezone.utc)) == "break"    # EDT: UTC-4
    assert market_state(datetime(2026, 11, 27, 21, 30, tzinfo=timezone.utc)) == "open"    # Fri 16:30 ET


def test_clean_candles_drops_weekend_and_bad_bars():
    import pandas as pd
    from goldbot.datasource import clean_candles
    times = pd.to_datetime(["2026-12-04 21:00", "2026-12-04 22:00", "2026-12-05 03:00", "2026-12-06 22:00",
                            "2026-12-06 23:00", "2026-12-07 00:00"], utc=True)
    df = pd.DataFrame({"time": times, "open": [10, 10, 10, 10, 10, 10], "high": [11, 10, 10, 10, 11, 9],
                       "low": [9, 10, 10, 10, 9, 8], "close": [10, 10, 10, 10, 10, 8.5]})
    out, removed = clean_candles(df, "H1")
    # Fri 16:00 ET kept; Fri 17:00 ET, Sat, Sun 17:00 ET dropped; Sun 18:00 ET kept; high < open dropped
    assert list(out["time"].dt.hour) == [21, 23]
    assert removed == {"weekend": 3, "invalid_ohlc": 1}


def test_run_once_writes_valid_app_files(tmp_path):
    s, src, db, n, eng = make(tmp_path)
    st = eng.run_once(WED)
    assert st["errors"] == [] and st["market"]["state"] == "open"
    assert set(st["timeframes"]) == {"M15", "H1"}
    for t in st["timeframes"].values():
        assert t["final_action"] in ("BUY", "SELL", "WAIT", "NO TRADE")
    for f in ("status.json", "signals.json", "performance.json", "events_cache.json"):
        json.loads((tmp_path / "data" / f).read_text(encoding="utf-8"), parse_constant=lambda c: pytest.fail(c))


def test_weekend_makes_no_data_requests(tmp_path):
    s, src, db, n, eng = make(tmp_path)
    called = []
    src.candles = lambda *a, **k: called.append(a)
    st = eng.run_once(datetime(2026, 11, 28, 12, tzinfo=timezone.utc))
    assert st["market"]["state"] == "closed" and not called


def test_signals_recorded_once_and_late_candles_ignored(tmp_path):
    s, src, db, n, eng = make(tmp_path, min_score=1, watch_score=0, require_htf_agreement=False)
    now = WED
    for _ in range(3):
        src.now = now
        eng.run_once(now)
        now += timedelta(minutes=15)
    rows = db.all_signals()
    assert rows, "min_score=1 should produce signals"
    assert len(rows) == len({(r["timeframe"], r["candle_time"], r["direction"]) for r in rows})
    for r in rows:  # every recorded signal came from a candle that closed <= max delay before entry
        tf_min = {"M15": 15, "H1": 60}[r["timeframe"]]
        close = pd.Timestamp(r["candle_time"]) + pd.Timedelta(minutes=tf_min)
        assert (pd.Timestamp(r["entry_time"]) - close).total_seconds() / 60 <= s.max_signal_delay_minutes
    # one alert per signal, even after re-runs
    signal_alerts = [m for m in n.sent if "SIGNAL" in m or "NO TRADE" in m]
    assert len(signal_alerts) <= len(rows)


def test_stale_data_blocks_signals_and_alerts_once(tmp_path):
    s, src, db, n, eng = make(tmp_path, min_score=1, watch_score=0, require_htf_agreement=False)
    src.now = WED - timedelta(hours=2)           # data stops 2 h ago
    eng.run_once(WED)
    eng.run_once(WED + timedelta(minutes=1))
    assert db.all_signals() == []
    assert sum("data problem" in m for m in n.sent) == 1


def test_closed_only_drops_forming_candle():
    df = pd.DataFrame({"time": pd.to_datetime(["2026-11-25 13:45", "2026-11-25 14:00"], utc=True),
                       "open": [1, 1], "high": [1, 1], "low": [1, 1], "close": [1, 1]})
    assert len(closed_only(df, "M15", WED)) == 1


def test_twelvedata_parsing(monkeypatch):
    s = settings(data_source="twelvedata")
    src = TwelveDataSource(s, "key")
    body = {"status": "ok", "values": [
        {"datetime": "2026-11-25 14:00:00", "open": "4001", "high": "4003", "low": "4000", "close": "4002"},
        {"datetime": "2026-11-25 13:55:00", "open": "4000", "high": "4002", "low": "3999", "close": "4001"}]}
    monkeypatch.setattr(src, "_get", lambda params: body)
    df = src.candles("M5", 2)
    assert list(df["close"]) == [4001.0, 4002.0] and str(df["time"].dt.tz) == "UTC"
    t = src.tick()
    assert t.bid == 4002.0 and t.ask == pytest.approx(4002.25)


def test_backtest_has_no_lookahead():
    """Appending future candles must not change any earlier decision."""
    s = settings()
    src = DemoSource(s)
    src.now = WED
    df = src.candles("M15", 900).iloc[:-1]
    spec = src.symbol_spec()
    ind_a, bars_a = precompute(df.iloc[:700], "M15", None)
    ind_b, bars_b = precompute(df, "M15", None)
    a = {b.i: (b.a.bull_score, b.a.bear_score, b.a.htf_trend) for b in bars_a}
    bb = {b.i: (b.a.bull_score, b.a.bear_score, b.a.htf_trend) for b in bars_b if b.i in a}
    assert a == bb
    rows = simulate(ind_b, bars_b, "M15", s, spec, None, {"min_score": 3, "require_htf_agreement": False})
    for r in rows:
        assert r["outcome"] in ("WIN", "LOSS", "EXPIRED") and r["r_multiple"] is not None


def test_forward_test_tracks_without_alerts_and_closes(tmp_path, monkeypatch):
    monkeypatch.setitem(engine_mod.SETUPS, "Volatility squeeze breakout", lambda a, r: ("BUY", None))
    s, src, db, n, eng = make(tmp_path, track_require_htf=False, min_score=6)
    eng.run_once(WED)
    eng.run_once(WED + timedelta(minutes=15))          # same H1 candle: no duplicate
    rows = db.tracked()
    assert len(rows) == 1 and rows[0]["timeframe"] == "H1" and rows[0]["outcome"] == "OPEN"
    assert rows[0]["sl"] < rows[0]["entry"] < rows[0]["tp"]
    assert not any("squeeze" in m.lower() or "tracking" in m.lower() for m in n.sent)  # never alerted
    later = WED + timedelta(days=2, hours=2)            # Friday, past the 48-candle expiry
    src.now = later
    eng.run_once(later)
    closed = db.tracked("id=?", (rows[0]["id"],))[0]
    assert closed["outcome"] in ("WIN", "LOSS", "EXPIRED") and closed["r_multiple"] is not None
    rep = json.loads((tmp_path / "data" / "tracking.json").read_text(encoding="utf-8"),
                     parse_constant=lambda c: pytest.fail(c))
    assert rep["setups"]["Volatility squeeze breakout"]["stats"]["closed"] >= 1


def test_tracking_config_validation():
    from goldbot.config import Settings, validate
    with pytest.raises(ValueError):
        validate(Settings(track_setups=["Holy grail"]))
    with pytest.raises(ValueError):
        validate(Settings(track_timeframes=["H4"]))


def test_telegram_connected_message_sent_once(tmp_path):
    s, src, db, n, eng = make(tmp_path)
    n.token, n.chat_id = "x", "1"
    n.send = lambda text: n.sent.append(text) or True       # no network
    sat = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)   # works even when the market is closed
    eng.run_once(sat)
    eng.run_once(sat + timedelta(minutes=15))
    assert sum("connected" in m for m in n.sent) == 1


def test_weekly_report_sunday_once_with_next_week_news(tmp_path):
    s, src, db, n, eng = make(tmp_path)
    (tmp_path / "events.yaml").write_text('- time: "2026-12-10 13:30"\n  name: "CPI inflation report (BLS)"\n'
                                          '  impact: high\n', encoding="utf-8")
    sat = datetime(2026, 12, 5, 21, tzinfo=timezone.utc)
    eng.run_once(sat)
    assert not any("Weekly report" in m for m in n.sent)          # not on Saturday
    sun_early = datetime(2026, 12, 6, 19, 30, tzinfo=timezone.utc)
    eng.run_once(sun_early)
    assert not any("Weekly report" in m for m in n.sent)          # not before 20:00 UTC
    sun = datetime(2026, 12, 6, 20, 15, tzinfo=timezone.utc)
    eng.run_once(sun)
    eng.run_once(sun + timedelta(minutes=15))
    reports = [m for m in n.sent if "Weekly report" in m]
    assert len(reports) == 1                                      # once per week
    assert "CPI inflation report" in reports[0] and "Thu 10 Dec 13:30 UTC" in reports[0]
    assert "Forward test" in reports[0]


def test_forward_verdict_is_honest():
    from goldbot.engine import forward_verdict, progress_bar
    assert "too early" in forward_verdict({"closed": 12, "expectancy_r": 0.5, "expectancy_ci95": (-0.2, 1.2)}, 0.19)
    assert "losing" in forward_verdict({"closed": 40, "expectancy_r": -0.4, "expectancy_ci95": (-0.7, -0.1)}, 0.19)
    assert "negative so far" in forward_verdict({"closed": 40, "expectancy_r": -0.05, "expectancy_ci95": (-0.4, 0.3)}, 0.19)
    assert "well below" in forward_verdict({"closed": 40, "expectancy_r": 0.05, "expectancy_ci95": (-0.3, 0.4)}, 0.19)
    assert "on track" in forward_verdict({"closed": 40, "expectancy_r": 0.2, "expectancy_ci95": (-0.1, 0.5)}, 0.19)
    v = forward_verdict({"closed": 120, "expectancy_r": 0.3, "expectancy_ci95": (0.05, 0.55)}, 0.19)
    assert "time to decide" in v and "above zero" in v
    assert progress_bar(23) == "▓▓░░░░░░░░ 23/100"
    assert progress_bar(150).endswith("100/100")
