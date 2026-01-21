#!/usr/bin/env python3
"""
Add the next-highest S&P 500 symbol (by SlickCharts ordering) that's not already
in the SQLite universe table.

Usage examples:
  python add_next_sp500_symbol.py --db /data/stocks.sqlite3
  python add_next_sp500_symbol.py --db /data/stocks.sqlite3 --exclude BRK.B
  python add_next_sp500_symbol.py --db /data/stocks.sqlite3 --exclude "BRK.B,BF.B"
  python add_next_sp500_symbol.py --db /data/stocks.sqlite3 --dry-run
"""

from __future__ import annotations

import argparse
import sqlite3
import time
from io import StringIO

import pandas as pd
import requests


SLICKCHARTS_URL = "https://www.slickcharts.com/sp500"


def normalize(sym: str) -> str:
    return str(sym).strip().upper()


def fetch_sp500_ranked_symbols() -> list[str]:
    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(SLICKCHARTS_URL, headers=headers, timeout=30)
    r.raise_for_status()

    tables = pd.read_html(StringIO(r.text))
    if not tables:
        raise RuntimeError("No tables returned by pandas.read_html().")

    df = tables[0].copy()
    if "Symbol" not in df.columns:
        raise RuntimeError(f"'Symbol' column not found. Columns: {df.columns.tolist()}")

    df["Symbol"] = df["Symbol"].map(normalize)
    symbols = df["Symbol"].tolist()

    # Keep order; remove any accidental empties
    return [s for s in symbols if s]


def open_db(db_path: str) -> sqlite3.Connection:
    con = sqlite3.connect(db_path)
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS universe (
            symbol TEXT PRIMARY KEY,
            created_ts_utc INTEGER
        );
        """
    )
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_universe_symbol ON universe(symbol);")
    con.commit()
    return con


def get_universe_set(con: sqlite3.Connection) -> set[str]:
    rows = con.execute("SELECT symbol FROM universe;").fetchall()
    return {normalize(r[0]) for r in rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, help="Path to stocks.sqlite3 (inside container: /data/stocks.sqlite3)")
    ap.add_argument(
        "--exclude",
        default="",
        help="Comma-separated list of symbols to skip (e.g., BRK.B,BF.B).",
    )
    ap.add_argument("--dry-run", action="store_true", help="Print the chosen symbol but do not insert.")
    args = ap.parse_args()

    exclude = {normalize(s) for s in args.exclude.split(",") if s.strip()}
    ranked = fetch_sp500_ranked_symbols()

    con = open_db(args.db)
    try:
        universe = get_universe_set(con)

        # Find next eligible (highest-ranked not already in universe, not excluded)
        chosen = None
        chosen_rank = None
        for i, sym in enumerate(ranked, start=1):  # i is 1-based rank on slickcharts
            if sym in exclude:
                continue
            if sym in universe:
                continue
            chosen = sym
            chosen_rank = i
            break

        if not chosen:
            print("No eligible symbol found (everything ranked is already in universe or excluded).")
            return 2

        print(f"Chosen: {chosen} (SlickCharts rank {chosen_rank})")
        print(f"Universe size before: {len(universe)}")

        if args.dry_run:
            print("Dry run: not inserting.")
            return 0

        now = int(time.time())
        cur = con.execute(
            "INSERT OR IGNORE INTO universe(symbol, created_ts_utc) VALUES (?, ?)",
            (chosen, now),
        )
        con.commit()

        universe_after = get_universe_set(con)
        print(f"Inserted rows: {cur.rowcount}")
        print(f"Universe size after: {len(universe_after)}")
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
