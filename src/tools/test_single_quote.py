from __future__ import annotations
import sys

from src.config import FINNHUB_TOKEN, SECONDS_BETWEEN_REQUESTS
from src.finnhub_client import FinnhubClient

def main() -> int:
    sym = sys.argv[1].upper() if len(sys.argv) > 1 else "AAPL"
    c = FinnhubClient(FINNHUB_TOKEN, seconds_between_requests=SECONDS_BETWEEN_REQUESTS)
    print(c.quote(sym))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
