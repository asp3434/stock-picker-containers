from __future__ import annotations

import json
import os
import time
import sqlite3
from datetime import datetime, timezone

from src.config import FINNHUB_TOKEN, DB_PATH, LOG_DIR, SECONDS_BETWEEN_REQUESTS
from src.db import connect, load_universe, upsert_snapshots
from src.finnhub_client import FinnhubClient
from src.market_hours import is_trading_window_mountain


def _ensure_logs():
    os.makedirs(LOG_DIR, exist_ok=True)


def _log(msg: str) -> None:
    print(msg, flush=True)
    try:
        with open(os.path.join(LOG_DIR, "collector.log"), "a") as f:
            f.write(msg + "\n")
    except Exception:
        pass


def _ensure_runs_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS runs (
            run_id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts_utc INTEGER NOT NULL UNIQUE,
            status TEXT NOT NULL,
            started_at_utc INTEGER NOT NULL,
            finished_at_utc INTEGER,
            symbols_total INTEGER,
            symbols_ok INTEGER,
            symbols_failed INTEGER,
            analyzed_at_utc INTEGER
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_status_analyzed ON runs(status, analyzed_at_utc)")
    conn.commit()


def _start_run(conn: sqlite3.Connection, ts_utc: int, symbols_total: int) -> int:
    _ensure_runs_table(conn)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT OR REPLACE INTO runs(ts_utc, status, started_at_utc, symbols_total, symbols_ok, symbols_failed, analyzed_at_utc)
        VALUES (?, 'running', ?, ?, 0, 0, NULL)
        """,
        (ts_utc, int(time.time()), int(symbols_total)),
    )
    conn.commit()
    row = cur.execute("SELECT run_id FROM runs WHERE ts_utc=?", (ts_utc,)).fetchone()
    return int(row[0]) if row else -1


def _finish_run(conn: sqlite3.Connection, ts_utc: int, ok: int, failed: int) -> None:
    status = "completed" if failed == 0 else "completed_with_errors"
    conn.execute(
        """
        UPDATE runs
        SET status=?,
            finished_at_utc=?,
            symbols_ok=?,
            symbols_failed=?
        WHERE ts_utc=?
        """,
        (status, int(time.time()), int(ok), int(failed), int(ts_utc)),
    )
    conn.commit()


def run_collector() -> int:
    _ensure_logs()

    if not is_trading_window_mountain() and os.getenv("FORCE_RUN", "0") != "1":
        _log("[collector] Outside trading window; exiting.")
        return 0

    if not FINNHUB_TOKEN:
        _log("[collector] FINNHUB_TOKEN not set; exiting.")
        return 2

    conn = connect(DB_PATH)
    symbols = load_universe(conn)
    if not symbols:
        _log("[collector] Universe table is empty. Run: python -m src.tools.build_universe_once")
        return 3

    client = FinnhubClient(
        FINNHUB_TOKEN,
        seconds_between_requests=SECONDS_BETWEEN_REQUESTS,
        timeout_seconds=120,
        max_retries=5,
        backoff_base_seconds=1.0,
        logger=_log,
    )

    ts_utc = int(datetime.now(timezone.utc).timestamp())
    run_id = _start_run(conn, ts_utc, len(symbols))
    _log(f"[collector] starting run_id={run_id} ts_utc={ts_utc} symbols={len(symbols)} sleep={SECONDS_BETWEEN_REQUESTS}s")

    rows = []
    ok = 0
    failed = 0

    for i, sym in enumerate(symbols, start=1):
        try:
            q = client.quote(sym)
            price = q.get("c")
            prev_close = q.get("pc")

            daily_pct = None
            if price is not None and prev_close not in (None, 0):
                daily_pct = (float(price) - float(prev_close)) / float(prev_close) * 100.0

            rows.append(
                {
                    "run_id": run_id,   # <- NEW
                    "ts_utc": ts_utc,
                    "symbol": sym,
                    "price": price,
                    "prev_close": prev_close,
                    "daily_pct": daily_pct,
                    "raw_json": json.dumps(q, separators=(",", ":")),
                }
            )
            ok += 1

            if i % 25 == 0:
                _log(f"[collector] progress {i}/{len(symbols)} ok={ok} failed={failed}")

        except Exception as e:
            failed += 1
            msg = str(e)
            if "token=" in msg:
                msg = "request failed (token redacted)"
            _log(f"[collector] ERROR symbol={sym} err={msg}")

    upsert_snapshots(conn, rows)
    _finish_run(conn, ts_utc, ok=ok, failed=failed)
    conn.close()

    _log(f"[collector] wrote {len(rows)} snapshot rows to {DB_PATH} ok={ok} failed={failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_collector())
