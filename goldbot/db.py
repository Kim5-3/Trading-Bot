"""SQLite storage: signals, key/value state, sent-alert log (duplicate prevention), backups."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA_VERSION = 3
JSON_COLS = ("indicators", "reasons", "patterns", "chart_patterns", "structure", "invalidation")

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL, symbol TEXT NOT NULL, timeframe TEXT NOT NULL, candle_time TEXT NOT NULL,
    direction TEXT NOT NULL, score INTEGER NOT NULL, grade TEXT NOT NULL,
    trend TEXT, htf_trend TEXT, regime TEXT, session TEXT, price REAL,
    entry REAL, sl REAL, tp REAL, sl_basis TEXT, reward_risk REAL, net_reward_risk REAL,
    spread REAL, slippage REAL, commission_per_lot REAL,
    lots REAL, risk_amount REAL, potential_loss REAL, potential_profit REAL, min_lot_risk REAL,
    loss_per_lot REAL, risk_status TEXT NOT NULL,
    entry_time TEXT NOT NULL, expires_at TEXT NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'OPEN', outcome_time TEXT, exit_price REAL, exit_kind TEXT,
    r_multiple REAL, pnl REAL, invalidated_at TEXT, invalidated_reason TEXT,
    indicators TEXT, reasons TEXT, patterns TEXT, chart_patterns TEXT, structure TEXT, invalidation TEXT,
    UNIQUE(timeframe, candle_time, direction)
);
CREATE INDEX IF NOT EXISTS idx_signals_outcome ON signals(outcome);
CREATE TABLE IF NOT EXISTS tracked (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    setup TEXT NOT NULL, created_at TEXT NOT NULL, timeframe TEXT NOT NULL, candle_time TEXT NOT NULL,
    direction TEXT NOT NULL, htf_trend TEXT, regime TEXT, session TEXT,
    entry REAL NOT NULL, sl REAL NOT NULL, tp REAL NOT NULL, spread REAL, slippage REAL, commission_per_lot REAL,
    entry_time TEXT NOT NULL, expires_at TEXT NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'OPEN', outcome_time TEXT, exit_price REAL, exit_kind TEXT, r_multiple REAL,
    conditions TEXT,
    UNIQUE(setup, timeframe, candle_time, direction)
);
-- Forward-test records are immutable: the original signal can never be edited, a closed result never
-- changed, and no row deleted. Only an OPEN row may receive its outcome once.
CREATE TRIGGER IF NOT EXISTS tracked_original_immutable
BEFORE UPDATE OF setup, created_at, timeframe, candle_time, direction, htf_trend, regime, session, entry, sl, tp,
    spread, slippage, commission_per_lot, entry_time, expires_at, conditions ON tracked
BEGIN SELECT RAISE(ABORT, 'forward-test records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS tracked_result_final
BEFORE UPDATE OF outcome, outcome_time, exit_price, exit_kind, r_multiple ON tracked WHEN OLD.outcome != 'OPEN'
BEGIN SELECT RAISE(ABORT, 'forward-test results are final once closed'); END;
CREATE TRIGGER IF NOT EXISTS tracked_no_delete
BEFORE DELETE ON tracked
BEGIN SELECT RAISE(ABORT, 'forward-test records cannot be deleted'); END;
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (key TEXT PRIMARY KEY, sent_at TEXT NOT NULL);
-- One row per checked candle: the verdict and why (the "why no signal" report). Kept 60 days.
CREATE TABLE IF NOT EXISTS candle_log (
    timeframe TEXT NOT NULL, candle_time TEXT NOT NULL, checked_at TEXT NOT NULL,
    direction TEXT, score INTEGER NOT NULL, kind TEXT NOT NULL, reason TEXT, missing TEXT,
    PRIMARY KEY (timeframe, candle_time));
"""


def session_of(ts: datetime) -> str:
    h = ts.hour  # UTC
    if 12 <= h < 16:
        return "London/NY overlap"
    if 7 <= h < 12:
        return "London"
    if 16 <= h < 21:
        return "New York"
    return "Asia"


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._migrate()
            self._conn.executescript(SCHEMA)
            self._conn.execute("INSERT OR REPLACE INTO state(key, value) VALUES ('schema_version', ?)",
                               (json.dumps(SCHEMA_VERSION),))

    def _migrate(self):
        c = self._conn
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "signals" in tables:
            cols = {r[1] for r in c.execute("PRAGMA table_info(signals)")}
            if "entry_time" not in cols:  # v1 schema: keep old rows, never delete data
                c.execute("ALTER TABLE signals RENAME TO signals_v1")
        if "tracked" in tables:
            cols = {r[1] for r in c.execute("PRAGMA table_info(tracked)")}
            if "conditions" not in cols:  # signal conditions recorded from Dec 2026; older rows stay NULL
                c.execute("ALTER TABLE tracked ADD COLUMN conditions TEXT")
        if "settings" in tables:
            c.execute("DROP TABLE settings")  # v1 dashboard settings; settings now live in config.yaml

    # ---------- state & alerts
    def get(self, key: str, default=None):
        with self._lock:
            r = self._conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def put(self, key: str, value) -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT OR REPLACE INTO state(key, value) VALUES (?, ?)", (key, json.dumps(value)))

    def alert_once(self, key: str) -> bool:
        """True the first time a key is seen (send the alert), False afterwards."""
        with self._lock, self._conn:
            cur = self._conn.execute("INSERT OR IGNORE INTO alerts(key, sent_at) VALUES (?, ?)",
                                     (key, datetime.now(timezone.utc).isoformat(timespec="seconds")))
            return cur.rowcount == 1

    # ---------- candle log
    def log_candle(self, row: dict, keep_days: int = 60) -> bool:
        """Record one checked candle (first verdict wins). True if it was new."""
        cols, marks = ", ".join(row), ", ".join("?" for _ in row)
        with self._lock, self._conn:
            cur = self._conn.execute(f"INSERT OR IGNORE INTO candle_log ({cols}) VALUES ({marks})", list(row.values()))
            if cur.rowcount:
                cutoff = (datetime.fromisoformat(row["checked_at"]) - timedelta(days=keep_days)).isoformat()
                self._conn.execute("DELETE FROM candle_log WHERE checked_at < ?", (cutoff,))
            return cur.rowcount == 1

    def candle_log(self, since: str) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(
                "SELECT * FROM candle_log WHERE candle_time >= ? ORDER BY candle_time", (since,))]

    # ---------- signals
    def insert_signal(self, row: dict) -> int | None:
        row = {k: (json.dumps(v) if k in JSON_COLS else v) for k, v in row.items()}
        cols, marks = ", ".join(row), ", ".join("?" for _ in row)
        with self._lock, self._conn:
            cur = self._conn.execute(f"INSERT OR IGNORE INTO signals ({cols}) VALUES ({marks})", list(row.values()))
            return cur.lastrowid if cur.rowcount else None

    def update_signal(self, signal_id: int, **values) -> None:
        sets = ", ".join(f"{k}=?" for k in values)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE signals SET {sets} WHERE id=?", [*values.values(), signal_id])

    def query(self, where: str = "1=1", args: tuple = (), order: str = "id", limit: int | None = None) -> list[dict]:
        q = f"SELECT * FROM signals WHERE {where} ORDER BY {order}" + (f" LIMIT {int(limit)}" if limit else "")
        with self._lock:
            return [self._row(r) for r in self._conn.execute(q, args)]

    def open_signals(self, timeframe: str | None = None) -> list[dict]:
        if timeframe:
            return self.query("outcome='OPEN' AND timeframe=?", (timeframe,))
        return self.query("outcome='OPEN'")

    def all_signals(self) -> list[dict]:
        return self.query()

    # ---------- forward-tested setups (tracking only: never alerted, never mixed with signals)
    def insert_tracked(self, row: dict) -> int | None:
        cols, marks = ", ".join(row), ", ".join("?" for _ in row)
        with self._lock, self._conn:
            cur = self._conn.execute(f"INSERT OR IGNORE INTO tracked ({cols}) VALUES ({marks})", list(row.values()))
            return cur.lastrowid if cur.rowcount else None

    def update_tracked(self, row_id: int, **values) -> None:
        sets = ", ".join(f"{k}=?" for k in values)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE tracked SET {sets} WHERE id=?", [*values.values(), row_id])

    def tracked(self, where: str = "1=1", args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(f"SELECT * FROM tracked WHERE {where} ORDER BY id", args)]

    def backup(self, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            target = sqlite3.connect(str(dest))
            with target:
                self._conn.backup(target)
            target.close()

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        d = dict(r)
        for k in JSON_COLS:
            if d.get(k):
                d[k] = json.loads(d[k])
        return d
