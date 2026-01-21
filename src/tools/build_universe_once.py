from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import List

from src.config import DB_PATH, LOG_DIR, FINNHUB_TOKEN, SECONDS_BETWEEN_REQUESTS
from src.db import connect, save_universe
from src.finnhub_client import FinnhubClient
from src.universe import build_universe_sp500_plus_nasdaq_nyse_via_finnhub_mcap


def _log(msg: str) -> None:
    print(msg, flush=True)
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, "universe_build.log"), "a") as f:
            f.write(msg + "\n")
    except Exception:
        pass


def _is_quote_usable(q: dict) -> bool:
    if not isinstance(q, dict):
        return False
    c = q.get("c")
    pc = q.get("pc")
    if c is None or pc is None:
        return False
    try:
        c = float(c)
        pc = float(pc)
    except Exception:
        return False
    if pc == 0:
        return False
    # common "dead" case
    if c == 0.0 and pc == 0.0:
        return False
    return True


def _validate_with_finnhub_quote(client: FinnhubClient, symbols: List[str]) -> List[str]:
    good: List[str] = []
    skipped: List[str] = []

    for i, sym in enumerate(symbols, start=1):
        try:
            q = client.quote(sym)
            if not _is_quote_usable(q):
                skipped.append(sym)
                _log(f"[universe] skip symbol={sym} reason=unusable_quote")
            else:
                good.append(sym)
        except PermissionError:
            skipped.append(sym)
            _log(f"[universe] skip symbol={sym} reason=permission_error(403)")
        except Exception as e:
            skipped.append(sym)
            _log(f"[universe] skip symbol={sym} reason=exception({e.__class__.__name__})")

        if i % 50 == 0 or i == len(symbols):
            _log(f"[universe] quote-validate progress {i}/{len(symbols)} kept={len(good)} skipped={len(skipped)}")

    if skipped:
        os.makedirs("/data", exist_ok=True)
        with open("/data/universe_skipped.txt", "w") as f:
            for s in skipped:
                f.write(s + "\n")
        _log(f"[universe] wrote skipped symbols to /data/universe_skipped.txt count={len(skipped)}")

    return good


def main() -> int:
    if not FINNHUB_TOKEN:
        raise RuntimeError("FINNHUB_TOKEN not set; cannot build universe.")

    client = FinnhubClient(
        FINNHUB_TOKEN,
        seconds_between_requests=SECONDS_BETWEEN_REQUESTS,
        timeout_seconds=120,
        max_retries=5,
        backoff_base_seconds=1.0,
        logger=_log,
    )

    # Build per your spec (Option A)
    raw_syms = build_universe_sp500_plus_nasdaq_nyse_via_finnhub_mcap(
        client=client,
        nasdaq_n=400,
        nyse_n=300,
        log=_log,
    )
    _log(f"[universe] built raw list size={len(raw_syms)} (before quote validation)")

    # Keep your old fix: drop symbols that Finnhub won't quote
    syms = _validate_with_finnhub_quote(client, raw_syms)
    _log(f"[universe] final list size={len(syms)} (after quote validation)")

    ts = int(datetime.now(timezone.utc).timestamp())
    conn = connect(DB_PATH)
    save_universe(conn, syms, source="sp500 + nasdaq400 + nyse300 (Finnhub mcap)", created_ts_utc=ts)
    conn.close()

    os.makedirs("/data", exist_ok=True)
    with open("/data/universe.txt", "w") as f:
        for s in syms:
            f.write(s + "\n")

    _log(f"[universe] saved {len(syms)} symbols to DB and /data/universe.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
