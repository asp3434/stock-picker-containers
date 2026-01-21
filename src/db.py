from __future__ import annotations

import os
import sqlite3
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence


def connect(db_path: str) -> sqlite3.Connection:
    db_dir = os.path.dirname(db_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("PRAGMA foreign_keys = ON;")
    cur.execute("PRAGMA journal_mode = WAL;")
    cur.execute("PRAGMA synchronous = NORMAL;")
    _ensure_schema(conn)
    return conn


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    cur = conn.cursor()
    try:
        rows = cur.execute(f"PRAGMA table_info({table})").fetchall()
    except sqlite3.OperationalError:
        return False
    for r in rows:
        # PRAGMA table_info columns: cid, name, type, notnull, dflt_value, pk
        if str(r["name"]) == column:
            return True
    return False


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """
    IMPORTANT: We must not create indexes that reference new columns (like scored_at_utc)
    until we have migrated older DBs (ALTER TABLE) to add those columns.
    """
    cur = conn.cursor()

    # 1) Create base tables (safe for fresh DBs; IF NOT EXISTS won't modify existing tables)
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS universe (
          symbol TEXT PRIMARY KEY,
          source TEXT,
          created_ts_utc INTEGER
        );

        CREATE TABLE IF NOT EXISTS runs (
          run_id INTEGER PRIMARY KEY AUTOINCREMENT,
          ts_utc INTEGER NOT NULL UNIQUE,
          status TEXT NOT NULL,
          symbols_total INTEGER NOT NULL,
          symbols_ok INTEGER NOT NULL DEFAULT 0,
          symbols_failed INTEGER NOT NULL DEFAULT 0,
          started_at_utc INTEGER NOT NULL,
          finished_at_utc INTEGER,
          analyzed_at_utc INTEGER
        );

        -- Run-aware snapshots (one row per symbol per run)
        CREATE TABLE IF NOT EXISTS snapshots (
          run_id INTEGER NOT NULL,
          ts_utc INTEGER NOT NULL,
          symbol TEXT NOT NULL,
          price REAL,
          prev_close REAL,
          daily_pct REAL,
          raw_json TEXT,
          PRIMARY KEY (run_id, symbol),
          FOREIGN KEY (run_id) REFERENCES runs(run_id)
        );

        -- Run-aware indicators (one row per symbol+timeframe per run)
        CREATE TABLE IF NOT EXISTS indicators (
          run_id INTEGER NOT NULL,
          ts_utc INTEGER NOT NULL,
          symbol TEXT NOT NULL,
          timeframe TEXT NOT NULL,
          price REAL,
          rsi14 REAL,
          macd_hist REAL,
          PRIMARY KEY (run_id, symbol, timeframe),
          FOREIGN KEY (run_id) REFERENCES runs(run_id)
        );

        -- Run-aware scores (one row per symbol per run)
        CREATE TABLE IF NOT EXISTS scores (
          run_id INTEGER NOT NULL,
          ts_utc INTEGER NOT NULL,
          symbol TEXT NOT NULL,
          score_total REAL NOT NULL,
          score_rsi REAL NOT NULL,
          score_price REAL NOT NULL,
          score_macd REAL NOT NULL,
          details_json TEXT,
          PRIMARY KEY (run_id, symbol),
          FOREIGN KEY (run_id) REFERENCES runs(run_id)
        );
        """
    )

    # 2) Migrations for older DBs
    # Add runs.scored_at_utc if missing
    if not _column_exists(conn, "runs", "scored_at_utc"):
        try:
            cur.execute("ALTER TABLE runs ADD COLUMN scored_at_utc INTEGER;")
        except sqlite3.OperationalError:
            # If something odd happens (e.g., table missing), ignore and proceed
            pass

    conn.commit()

    # 3) Create indexes (after migrations so columns exist)
    cur.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_runs_ts ON runs(ts_utc);
        CREATE INDEX IF NOT EXISTS idx_snapshots_symbol_ts ON snapshots(symbol, ts_utc);
        CREATE INDEX IF NOT EXISTS idx_snapshots_run ON snapshots(run_id);
        CREATE INDEX IF NOT EXISTS idx_indicators_run ON indicators(run_id);
        CREATE INDEX IF NOT EXISTS idx_indicators_symbol_ts ON indicators(symbol, ts_utc);
        CREATE INDEX IF NOT EXISTS idx_scores_run ON scores(run_id);
        CREATE INDEX IF NOT EXISTS idx_scores_symbol_ts ON scores(symbol, ts_utc);
        """
    )

    # This index references scored_at_utc; only create if the column exists.
    if _column_exists(conn, "runs", "scored_at_utc"):
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_runs_analyzed_scored ON runs(analyzed_at_utc, scored_at_utc);"
        )

    conn.commit()


def get_db_path() -> str:
    return os.getenv("DB_PATH", "/data/stocks.sqlite3")


def load_universe(conn: sqlite3.Connection) -> List[str]:
    cur = conn.cursor()
    rows = cur.execute("SELECT symbol FROM universe ORDER BY symbol").fetchall()
    return [r["symbol"] for r in rows]


def save_universe(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    source: str = "build_universe_once",
    created_ts_utc: Optional[int] = None,
) -> int:
    created_ts_utc = int(created_ts_utc or time.time())
    cur = conn.cursor()

    rows = [(s.strip().upper(), source, created_ts_utc) for s in symbols if s and s.strip()]
    cur.executemany(
        """
        INSERT OR REPLACE INTO universe(symbol, source, created_ts_utc)
        VALUES (?,?,?)
        """,
        rows,
    )
    conn.commit()
    return len(rows)


def upsert_snapshots(conn: sqlite3.Connection, rows: Iterable[Dict[str, Any]]) -> None:
    rows = list(rows)
    if not rows:
        return

    cur = conn.cursor()
    cur.executemany(
        """
        INSERT OR REPLACE INTO snapshots(run_id, ts_utc, symbol, price, prev_close, daily_pct, raw_json)
        VALUES (:run_id, :ts_utc, :symbol, :price, :prev_close, :daily_pct, :raw_json)
        """,
        rows,
    )
    conn.commit()
