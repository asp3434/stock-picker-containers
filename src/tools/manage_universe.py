# src/tools/manage_universe.py
from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

from src.db import connect, get_db_path


UNIVERSE_TXT_PATH = "/data/universe.txt"


def _log(msg: str) -> None:
    print(msg, flush=True)


def _norm_symbol(s: str) -> str:
    return (s or "").strip().upper()


def _norm_symbols(symbols: Iterable[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for s in symbols:
        sym = _norm_symbol(s)
        if not sym:
            continue
        if sym not in seen:
            out.append(sym)
            seen.add(sym)
    return out


def _ensure_data_dir() -> None:
    os.makedirs("/data", exist_ok=True)


def _write_universe_txt_from_db(conn: sqlite3.Connection, path: str = UNIVERSE_TXT_PATH) -> None:
    """
    Rewrites /data/universe.txt to match the DB universe table exactly.
    """
    _ensure_data_dir()
    cur = conn.cursor()
    rows = cur.execute("SELECT symbol FROM universe ORDER BY symbol").fetchall()
    with open(path, "w") as f:
        for r in rows:
            f.write(f"{r['symbol']}\n")


def list_universe(conn: sqlite3.Connection) -> List[str]:
    cur = conn.cursor()
    rows = cur.execute("SELECT symbol FROM universe ORDER BY symbol").fetchall()
    return [r["symbol"] for r in rows]


def add_symbols_to_universe(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    source: str = "manual_add",
    created_ts_utc: Optional[int] = None,
    also_write_universe_txt: bool = True,
) -> int:
    """
    Adds symbols to universe table so collector starts including them in hourly snapshots.
    Safe to call multiple times; uses INSERT OR REPLACE.

    Returns count actually written (deduped input count).
    """
    syms = _norm_symbols(symbols)
    if not syms:
        return 0

    created_ts_utc = int(created_ts_utc or time.time())
    cur = conn.cursor()
    cur.executemany(
        """
        INSERT OR REPLACE INTO universe(symbol, source, created_ts_utc)
        VALUES (?,?,?)
        """,
        [(s, source, created_ts_utc) for s in syms],
    )
    conn.commit()

    if also_write_universe_txt:
        _write_universe_txt_from_db(conn)

    return len(syms)


def remove_symbols_everywhere(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    also_write_universe_txt: bool = True,
) -> dict:
    """
    Removes symbols from:
      - universe (so they are never queried again)
      - snapshots, indicators, scores (purges historical rows for that symbol)

    Returns a dict with row counts deleted per table.
    """
    syms = _norm_symbols(symbols)
    if not syms:
        return {"universe": 0, "snapshots": 0, "indicators": 0, "scores": 0}

    cur = conn.cursor()

    # Delete in "child" tables first (not strictly required here, but it's tidy)
    deleted_scores = 0
    try:
        deleted_scores = cur.execute(
            f"DELETE FROM scores WHERE symbol IN ({','.join(['?']*len(syms))})",
            syms,
        ).rowcount
    except sqlite3.OperationalError:
        # scores table may not exist in some older DBs; ignore gracefully
        deleted_scores = 0

    deleted_indicators = cur.execute(
        f"DELETE FROM indicators WHERE symbol IN ({','.join(['?']*len(syms))})",
        syms,
    ).rowcount

    deleted_snapshots = cur.execute(
        f"DELETE FROM snapshots WHERE symbol IN ({','.join(['?']*len(syms))})",
        syms,
    ).rowcount

    deleted_universe = cur.execute(
        f"DELETE FROM universe WHERE symbol IN ({','.join(['?']*len(syms))})",
        syms,
    ).rowcount

    conn.commit()

    if also_write_universe_txt:
        _write_universe_txt_from_db(conn)

    return {
        "universe": int(deleted_universe or 0),
        "snapshots": int(deleted_snapshots or 0),
        "indicators": int(deleted_indicators or 0),
        "scores": int(deleted_scores or 0),
    }


def remove_symbols_from_universe_only(
    conn: sqlite3.Connection,
    symbols: Sequence[str],
    also_write_universe_txt: bool = True,
) -> int:
    """
    Removes symbols from universe ONLY (does not purge historical data).
    This guarantees they won't be queried going forward.
    """
    syms = _norm_symbols(symbols)
    if not syms:
        return 0

    cur = conn.cursor()
    deleted = cur.execute(
        f"DELETE FROM universe WHERE symbol IN ({','.join(['?']*len(syms))})",
        syms,
    ).rowcount
    conn.commit()

    if also_write_universe_txt:
        _write_universe_txt_from_db(conn)

    return int(deleted or 0)


# ----------------------------
# Optional: simple CLI
# ----------------------------

def _usage() -> str:
    return (
        "Usage:\n"
        "  python -m src.tools.manage_universe list\n"
        "  python -m src.tools.manage_universe add AAPL MSFT ...\n"
        "  python -m src.tools.manage_universe remove_universe_only SYMBOL ...\n"
        "  python -m src.tools.manage_universe remove_everywhere SYMBOL ...\n"
    )


def main(argv: Optional[List[str]] = None) -> int:
    import sys

    argv = list(argv or sys.argv[1:])
    if not argv:
        _log(_usage())
        return 2

    cmd = argv[0].strip().lower()
    args = argv[1:]

    db_path = get_db_path()
    conn = connect(db_path)

    try:
        if cmd == "list":
            syms = list_universe(conn)
            for s in syms:
                print(s)
            _log(f"[manage_universe] universe_count={len(syms)}")
            return 0

        if cmd == "add":
            if not args:
                _log("error: no symbols provided\n" + _usage())
                return 2
            n = add_symbols_to_universe(conn, args, source="manual_add")
            _log(f"[manage_universe] added={n}")
            return 0

        if cmd == "remove_universe_only":
            if not args:
                _log("error: no symbols provided\n" + _usage())
                return 2
            n = remove_symbols_from_universe_only(conn, args)
            _log(f"[manage_universe] removed_from_universe={n}")
            return 0

        if cmd == "remove_everywhere":
            if not args:
                _log("error: no symbols provided\n" + _usage())
                return 2
            counts = remove_symbols_everywhere(conn, args)
            _log(
                "[manage_universe] removed_everywhere "
                + " ".join([f"{k}={v}" for k, v in counts.items()])
            )
            return 0

        _log("error: unknown command\n" + _usage())
        return 2

    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
