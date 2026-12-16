import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from goldbot import promotion as p
from goldbot.db import Database

T0 = datetime(2026, 1, 5, tzinfo=timezone.utc)


def trades(rs, regime="range", entry=2000.0, sl=1990.0, spread=0.25, slippage=0.1):
    return [{"outcome": "WIN" if x > 0 else "LOSS", "r_multiple": x, "regime": regime, "entry": entry, "sl": sl,
             "spread": spread, "slippage": slippage, "outcome_time": (T0 + timedelta(hours=i)).isoformat()}
            for i, x in enumerate(rs)]


def gates(res):
    return {g["gate"]: g["ok"] for g in res["gates"]}


def test_too_early_is_forward_testing():
    res = p.assess(trades([2.0, -1.0] * 10), 0.2)
    assert res["status"] == p.TESTING and res["closed"] == 20


def test_100_trades_is_not_enough_on_its_own():
    # 100 trades, average exactly zero: sample gate passes, but it must not be eligible
    res = p.assess(trades([2.0, -1.0, -1.0] * 34), 0.2)
    assert res["closed"] == 102 and gates(res)["Sample"]
    assert res["status"] in (p.WATCH, p.ON_TRACK) and res["status"] != p.ELIGIBLE


def test_strong_steady_edge_is_eligible_for_review():
    res = p.assess(trades([2.0, -1.0] * 60), 0.3)          # +0.5R per trade, 120 trades
    assert res["status"] == p.ELIGIBLE, res["gates"]
    assert res["gates_passed"] == res["gates_total"] == 6
    assert "you decide" in res["explain"]


def test_unstable_edge_fails_stability():
    rs = [-1.0] * 50 + [2.0, 2.0, -1.0] * 24                # bad first half, good second half
    res = p.assess(trades(rs), None)
    assert not gates(res)["Stability"] and res["status"] != p.ELIGIBLE


def test_costs_gate_uses_stop_distance():
    rs = [2.0, -1.0, -1.0, 2.0, -1.0, -1.0, 2.0, -1.0, 2.0, -1.0] * 12   # +0.2R
    tight = p.assess(trades(rs, entry=2000.0, sl=1998.0), None)          # costs = 0.45 / 2 = 0.225R
    wide = p.assess(trades(rs, entry=2000.0, sl=1980.0), None)
    assert not gates(tight)["Costs"] and gates(wide)["Costs"]


def test_losing_regime_blocks_promotion():
    good = trades([2.0, -1.0] * 50, regime="squeeze")
    bad = trades([-1.0, -1.0, -1.0, 2.0] * 5, regime="trend_up")       # 20 trades at -0.25R
    res = p.assess(good + bad, None)
    assert not gates(res)["Regimes"] and "Trending up" in [g for g in res["gates"] if g["gate"] == "Regimes"][0]["detail"]


def test_backtest_gate():
    res = p.assess(trades([2.0, -1.0, -1.0, 2.0, -1.0] * 24), 1.0)      # +0.2R vs backtest +1.0R
    assert not gates(res)["Backtest"]


def test_deterioration_downgrades_automatically():
    rs = [2.0, -1.0] * 40 + [-1.0] * 30                     # good, then 30 straight losses
    res = p.assess(trades(rs), 0.3)
    assert res["status"] == p.WATCH and any("last 30" in w for w in res["warnings"])
    assert p.changed(p.ON_TRACK, p.WATCH) == "down" and p.changed(p.WATCH, p.ELIGIBLE) == "up"
    assert p.changed(None, p.TESTING) is None and p.changed(p.WATCH, p.WATCH) is None


def test_clearly_losing_is_demoted():
    res = p.assess(trades([-1.0, -1.0, -1.0, 2.0] * 15 + [-1.0] * 10), 0.3)
    assert res["status"] == p.DEMOTED


def test_live_rules_say_supported():
    res = p.assess(trades([2.0, -1.0] * 60), 0.1, live=True)
    assert res["status"] == "SUPPORTED" and p.changed(p.ON_TRACK, "SUPPORTED") == "up"


def _row(**kw):
    base = {"setup": "X", "created_at": "2026-12-16T10:00:00+00:00", "timeframe": "H1",
            "candle_time": "2026-12-16T09:00:00+00:00", "direction": "BUY", "entry": 2000.0, "sl": 1990.0, "tp": 2020.0,
            "entry_time": "2026-12-16T10:00:00+00:00", "expires_at": "2026-12-18T10:00:00+00:00",
            "conditions": json.dumps({"votes": ["Trend: x"]})}
    base.update(kw)
    return base


def test_forward_test_records_are_immutable(tmp_path):
    db = Database(tmp_path / "t.db")
    rid = db.insert_tracked(_row())
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        db.update_tracked(rid, entry=1999.0)
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        db.update_tracked(rid, conditions="{}")
    db.update_tracked(rid, outcome="WIN", outcome_time="2026-12-16T12:00:00+00:00", exit_price=2020.0,
                      exit_kind="TP", r_multiple=1.9)      # an OPEN row receives its result once
    with pytest.raises(sqlite3.DatabaseError, match="final"):
        db.update_tracked(rid, r_multiple=2.5)
    with pytest.raises(sqlite3.DatabaseError, match="deleted"):
        with db._conn:
            db._conn.execute("DELETE FROM tracked WHERE id=?", (rid,))
    row = db.tracked()[0]
    assert row["entry"] == 2000.0 and row["r_multiple"] == 1.9 and json.loads(row["conditions"])["votes"]


def test_old_database_gets_conditions_column(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE tracked (id INTEGER PRIMARY KEY AUTOINCREMENT, setup TEXT NOT NULL, created_at TEXT NOT NULL,
        timeframe TEXT NOT NULL, candle_time TEXT NOT NULL, direction TEXT NOT NULL, htf_trend TEXT, regime TEXT, session TEXT,
        entry REAL NOT NULL, sl REAL NOT NULL, tp REAL NOT NULL, spread REAL, slippage REAL, commission_per_lot REAL,
        entry_time TEXT NOT NULL, expires_at TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT 'OPEN', outcome_time TEXT,
        exit_price REAL, exit_kind TEXT, r_multiple REAL, UNIQUE(setup, timeframe, candle_time, direction))""")
    con.execute("INSERT INTO tracked (setup, created_at, timeframe, candle_time, direction, entry, sl, tp, entry_time, "
                "expires_at, outcome, r_multiple) VALUES ('X','a','H1','b','BUY',1,0,3,'c','d','LOSS',-1)")
    con.commit()
    con.close()
    db = Database(path)
    rows = db.tracked()
    assert len(rows) == 1 and rows[0]["conditions"] is None and rows[0]["r_multiple"] == -1
    with pytest.raises(sqlite3.DatabaseError):
        db.update_tracked(rows[0]["id"], r_multiple=0.5)
