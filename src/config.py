import os

FINNHUB_TOKEN = os.getenv("FINNHUB_TOKEN", "").strip()
DB_PATH = os.getenv("DB_PATH", "/data/stocks.sqlite3")
LOG_DIR = os.getenv("LOG_DIR", "/data/logs")

# More intuitive than "requests per second":
# e.g. 1.5 => one request every 1.5 seconds
SECONDS_BETWEEN_REQUESTS = float(os.getenv("SECONDS_BETWEEN_REQUESTS", "1.5"))

if not FINNHUB_TOKEN:
    # collector/analyzer tools can still run without token (e.g., analysis),
    # but collector/test_quote require it.
    pass