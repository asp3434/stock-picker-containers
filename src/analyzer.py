from __future__ import annotations

import time
import sqlite3

import numpy as np

from .db import connect, get_db_path
from .indicators import rsi as rsi_calc, macd_histogram_adaptive
from .series import TIMEFRAMES, snapshots_to_series, resample_last


def _log(msg: str) -> None:
    print(msg, flush=True)


def _get_next_run_to_analyze(conn: sqlite3.Connection):
    cur = conn.cursor()
    row = cur.execute(
        """
        SELECT run_id, ts_utc
        FROM runs
        WHERE status IN ('completed','completed_with_errors')
          AND analyzed_at_utc IS NULL
        ORDER BY ts_utc ASC
        LIMIT 1
        """
    ).fetchone()
    return row


def _load_universe(conn: sqlite3.Connection) -> list[str]:
    cur = conn.cursor()
    rows = cur.execute("SELECT symbol FROM universe ORDER BY symbol").fetchall()
    return [r["symbol"] for r in rows]


def _load_history(conn: sqlite3.Connection, symbol: str, ts_utc: int, max_points: int = 4000):
    """
    Load snapshot history up to ts_utc (inclusive). 4000 points is plenty for 1h,4h,daily, etc.
    """
    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT ts_utc, price
        FROM snapshots
        WHERE symbol = ?
          AND ts_utc <= ?
          AND price IS NOT NULL
        ORDER BY ts_utc ASC
        LIMIT ?
        """,
        (symbol, ts_utc, max_points),
    ).fetchall()
    return rows


def _adaptive_rsi(closes: np.ndarray, target_period: int = 14, min_period: int = 5):
    """
    Returns (rsi_value, period_used) or (None, None).

    - If we have enough candles for RSI(target_period), use it.
    - Otherwise, compute RSI with a shorter period based on available candles,
      but only if we have at least (min_period + 1) closes.

    Note: This is still Wilder RSI; it's just not necessarily RSI(14) early on.
    We store it into the existing rsi14 column for now.
    """
    if closes is None:
        return None, None
    n = len(closes)
    if n < (min_period + 1):
        return None, None
    period = min(int(target_period), n - 1)
    if period < min_period:
        return None, None
    return rsi_calc(closes, period=period), period


def main() -> int:
    db_path = get_db_path()
    conn = connect(db_path)

    run = _get_next_run_to_analyze(conn)
    if not run:
        _log("[analyzer] no pending runs")
        return 0

    run_id = int(run["run_id"])
    ts_utc = int(run["ts_utc"])
    _log(f"[analyzer] analyzing run_id={run_id} ts_utc={ts_utc}")

    symbols = _load_universe(conn)
    if not symbols:
        _log("[analyzer] universe is empty")
        return 2

    cur = conn.cursor()
    written = 0

    # Optional counters so you can see how quickly indicators "come alive"
    rsi_nonnull = 0
    macd_nonnull = 0

    for i, symbol in enumerate(symbols, start=1):
        rows = _load_history(conn, symbol, ts_utc)
        s = snapshots_to_series(rows)

        for tf in TIMEFRAMES:
            rs = resample_last(s, tf.rule)
            if rs.empty:
                price = None
                rsi_val = None
                mh = None
            else:
                closes = rs.values.astype(float)
                price = float(closes[-1])

                # Adaptive RSI (Wilder) – uses RSI(14) when possible, otherwise shorter
                rsi_val, period_used = _adaptive_rsi(closes, target_period=14, min_period=5)

                # Adaptive MACD histogram – uses 12/26/9 when possible, otherwise 6/13/5
                mh, macd_mode = macd_histogram_adaptive(closes)

                if rsi_val is not None:
                    rsi_nonnull += 1
                if mh is not None:
                    macd_nonnull += 1

            cur.execute(
                """
                INSERT OR REPLACE INTO indicators(run_id, ts_utc, symbol, timeframe, price, rsi14, macd_hist)
                VALUES (?,?,?,?,?,?,?)
                """,
                (run_id, ts_utc, symbol, tf.name, price, rsi_val, mh),
            )
            written += 1

        if i % 25 == 0 or i == len(symbols):
            _log(
                f"[analyzer] progress {i}/{len(symbols)} "
                f"indicator_rows_written={written} rsi_nonnull={rsi_nonnull} macd_nonnull={macd_nonnull}"
            )

    conn.commit()
    cur.execute("UPDATE runs SET analyzed_at_utc=? WHERE run_id=?", (int(time.time()), run_id))
    conn.commit()

    _log(f"[analyzer] finished run_id={run_id} total_indicator_rows={written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
