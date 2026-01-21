from __future__ import annotations

import time
from io import StringIO
from typing import Optional, Iterable, Dict, List, Tuple

import pandas as pd
import requests

from .finnhub_client import FinnhubClient


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
}


def _fetch_html(url: str, timeout: int = 30, retries: int = 3, backoff_s: float = 2.0) -> str:
    last_err: Optional[Exception] = None
    with requests.Session() as s:
        s.headers.update(DEFAULT_HEADERS)
        for attempt in range(1, retries + 1):
            try:
                resp = s.get(url, timeout=timeout)
                if resp.status_code >= 400:
                    snippet = resp.text[:200].replace("\n", " ")
                    raise RuntimeError(f"HTTP {resp.status_code} from {url}. Body starts: {snippet}")
                return resp.text
            except Exception as e:
                last_err = e
                if attempt < retries:
                    time.sleep(backoff_s * attempt)
    raise RuntimeError(f"Failed to fetch {url} after {retries} attempts. Last error: {last_err}")


def _read_tables_from_url(url: str) -> list[pd.DataFrame]:
    html = _fetch_html(url)
    return pd.read_html(StringIO(html))


def _read_first_table_from_url(url: str) -> pd.DataFrame:
    tables = _read_tables_from_url(url)
    if not tables:
        raise RuntimeError(f"No tables found at {url}")
    return tables[0]


def _find_symbol_col(df: pd.DataFrame) -> str:
    for c in ["Symbol", "symbol", "Ticker", "ticker", "Code", "code"]:
        if c in df.columns:
            return c
    raise RuntimeError(f"Could not find a Symbol/Ticker column. Columns: {list(df.columns)}")


def get_sp500_all() -> list[str]:
    """
    Pulls all S&P 500 tickers (StockAnalysis typically reports ~503 tickers due to share classes).
    """
    df = _read_first_table_from_url("https://stockanalysis.com/list/sp-500-stocks/")
    sym_col = _find_symbol_col(df)
    syms = df[sym_col].astype(str).str.strip().str.upper().tolist()
    syms = [s for s in syms if s]
    if len(syms) < 450:
        raise RuntimeError(f"Only got {len(syms)} S&P symbols; expected ~500+.")
    seen = set()
    out: list[str] = []
    for s in syms:
        if s not in seen:
            out.append(s)
            seen.add(s)
    return out


def _symbol_dir_by_mic(client: FinnhubClient) -> Dict[str, str]:
    """
    Returns {symbol -> mic} for US exchange directory.
    We trust Finnhub's /stock/symbol?exchange=US for the complete directory. :contentReference[oaicite:4]{index=4}
    """
    rows = client.stock_symbols("US")
    out: Dict[str, str] = {}
    for r in rows:
        sym = str(r.get("symbol") or "").strip().upper()
        mic = str(r.get("mic") or "").strip().upper()
        typ = str(r.get("type") or "").strip().lower()

        # Filter to "Common Stock" only when type is available.
        # Finnhub uses values like "Common Stock" in many directories, but it can vary.
        # We'll keep rows with empty type too, just in case.
        if not sym:
            continue
        if typ and "stock" not in typ:
            continue

        # keep last-seen mic for symbol (should be stable)
        out[sym] = mic
    return out


def _market_cap_for_symbol(client: FinnhubClient, symbol: str) -> Optional[float]:
    """
    Uses Company Profile 2 marketCapitalization. :contentReference[oaicite:5]{index=5}
    """
    prof = client.company_profile2(symbol)
    mc = prof.get("marketCapitalization")
    if mc is None:
        return None
    try:
        return float(mc)
    except Exception:
        return None


def _rank_by_mcap(
    client: FinnhubClient,
    symbols: Iterable[str],
    log,
) -> List[Tuple[str, float]]:
    """
    Returns list of (symbol, market_cap) sorted by market cap desc.
    """
    pairs: List[Tuple[str, float]] = []
    skipped = 0
    total = 0

    for sym in symbols:
        total += 1
        try:
            mc = _market_cap_for_symbol(client, sym)
            if mc is None or mc <= 0:
                skipped += 1
            else:
                pairs.append((sym, mc))
        except PermissionError:
            skipped += 1
        except Exception:
            skipped += 1

        if total % 100 == 0:
            log(f"[universe] mcap progress {total} fetched={len(pairs)} skipped={skipped}")

    pairs.sort(key=lambda x: x[1], reverse=True)
    return pairs


def build_universe_sp500_plus_nasdaq_nyse_via_finnhub_mcap(
    client: FinnhubClient,
    nasdaq_n: int = 400,
    nyse_n: int = 300,
    log=print,
) -> list[str]:
    """
    Universe:
      - all SP500 tickers (membership from StockAnalysis)
      - top nasdaq_n NASDAQ by market cap excluding SP500
      - top nyse_n NYSE by market cap excluding SP500 and NASDAQ selection
    Ranking is done via Finnhub Company Profile 2 marketCapitalization. :contentReference[oaicite:6]{index=6}
    Exchange membership is determined via Finnhub US symbol directory MIC codes. :contentReference[oaicite:7]{index=7}
    """
    sp = get_sp500_all()
    sp_set = set(sp)
    log(f"[universe] SP500 symbols={len(sp)}")

    sym_to_mic = _symbol_dir_by_mic(client)
    log(f"[universe] Finnhub US directory symbols={len(sym_to_mic)}")

    NASDAQ_MICS = {"XNAS"}  # NASDAQ
    NYSE_MICS = {"XNYS"}    # NYSE

    nasdaq_candidates = [s for s, mic in sym_to_mic.items() if mic in NASDAQ_MICS and s not in sp_set]
    log(f"[universe] NASDAQ candidates (excluding SP500)={len(nasdaq_candidates)}")

    # Rank NASDAQ candidates by market cap
    nas_pairs = _rank_by_mcap(client, nasdaq_candidates, log=log)
    nas = [s for s, _ in nas_pairs[:nasdaq_n]]
    if len(nas) < nasdaq_n:
        raise RuntimeError(f"Only got {len(nas)} NASDAQ symbols with market cap; expected {nasdaq_n}.")

    nas_set = set(nas)
    exclude = sp_set | nas_set

    nyse_candidates = [s for s, mic in sym_to_mic.items() if mic in NYSE_MICS and s not in exclude]
    log(f"[universe] NYSE candidates (excluding SP500+NASDAQ selection)={len(nyse_candidates)}")

    ny_pairs = _rank_by_mcap(client, nyse_candidates, log=log)
    ny = [s for s, _ in ny_pairs[:nyse_n]]
    if len(ny) < nyse_n:
        raise RuntimeError(f"Only got {len(ny)} NYSE symbols with market cap; expected {nyse_n}.")

    universe = sp + nas + ny

    # Deduplicate preserving order (should already be unique by construction)
    seen = set()
    out: list[str] = []
    for s in universe:
        if s and s not in seen:
            out.append(s)
            seen.add(s)

    log(f"[universe] final universe size={len(out)} (SP500={len(sp)}, NASDAQ={len(nas)}, NYSE={len(ny)})")
    return out
