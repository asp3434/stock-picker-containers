from __future__ import annotations
import sys

from src.analyzer import run_analyzer

def main() -> int:
    sym = sys.argv[1].upper() if len(sys.argv) > 1 else "AAPL"
    # analyze latest timestamp for just one symbol
    return run_analyzer(ts_utc=None, only_symbol=sym)

if __name__ == "__main__":
    raise SystemExit(main())
