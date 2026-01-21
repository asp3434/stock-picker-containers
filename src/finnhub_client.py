from __future__ import annotations

import time
from typing import Any, Dict, Optional, List

import requests


class FinnhubClient:
    """
    Thin Finnhub client with:
      - request throttling between calls
      - retries for transient failures (429/502/503/504)
      - 2-minute timeout per request
      - token-safe logging (never prints URL with token)
    """

    BASE_URL = "https://finnhub.io/api/v1"
    RETRY_STATUS_CODES = {429, 502, 503, 504}

    def __init__(
        self,
        token: str,
        seconds_between_requests: float = 1.5,
        session: Optional[requests.Session] = None,
        timeout_seconds: int = 120,
        max_retries: int = 5,
        backoff_base_seconds: float = 1.0,
        logger=None,
    ):
        self.token = token.strip() if token else ""
        self.min_interval = max(0.0, float(seconds_between_requests))
        self._last_call = 0.0
        self.session = session or requests.Session()

        self.timeout_seconds = int(timeout_seconds)
        self.max_retries = int(max_retries)
        self.backoff_base_seconds = float(backoff_base_seconds)

        self.logger = logger

    def _log(self, msg: str) -> None:
        if self.logger:
            try:
                self.logger(msg)
                return
            except Exception:
                pass
        print(msg, flush=True)

    def _throttle(self) -> None:
        if self.min_interval <= 0:
            return
        now = time.time()
        dt = now - self._last_call
        if dt < self.min_interval:
            time.sleep(self.min_interval - dt)
        self._last_call = time.time()

    def _sleep_backoff(self, attempt: int, retry_after: Optional[float] = None) -> None:
        if retry_after is not None and retry_after > 0:
            sleep_s = retry_after
        else:
            sleep_s = min(30.0, self.backoff_base_seconds * (2 ** (attempt - 1)))
        self._log(f"[collector] retry sleeping {sleep_s:.1f}s")
        time.sleep(sleep_s)

    def _get_json(self, path: str, params: Dict[str, Any]) -> Any:
        if not self.token:
            raise RuntimeError("FINNHUB_TOKEN not set")

        url = f"{self.BASE_URL}{path}"
        params = dict(params)
        params["token"] = self.token

        last_err: Optional[Exception] = None

        for attempt in range(0, self.max_retries + 1):
            self._throttle()

            try:
                resp = self.session.get(url, params=params, timeout=self.timeout_seconds)
            except requests.Timeout as e:
                last_err = e
                if attempt < self.max_retries:
                    self._log(f"[collector] retry attempt={attempt+1}/{self.max_retries} path={path} reason=timeout({self.timeout_seconds}s)")
                    self._sleep_backoff(attempt + 1)
                    continue
                raise RuntimeError(f"timeout after {self.timeout_seconds}s") from e
            except requests.RequestException as e:
                last_err = e
                if attempt < self.max_retries:
                    self._log(f"[collector] retry attempt={attempt+1}/{self.max_retries} path={path} reason=request_exception({e.__class__.__name__})")
                    self._sleep_backoff(attempt + 1)
                    continue
                raise RuntimeError(f"request error: {e.__class__.__name__}") from e

            if resp.status_code == 403:
                raise PermissionError(f"403 Forbidden from Finnhub ({path}). Check token / plan / endpoint access.")

            if resp.status_code in self.RETRY_STATUS_CODES:
                if attempt < self.max_retries:
                    retry_after = None
                    if resp.status_code == 429:
                        ra = resp.headers.get("Retry-After")
                        try:
                            retry_after = float(ra) if ra is not None else None
                        except Exception:
                            retry_after = None

                    self._log(f"[collector] retry attempt={attempt+1}/{self.max_retries} path={path} http={resp.status_code}")
                    self._sleep_backoff(attempt + 1, retry_after=retry_after)
                    continue
                raise RuntimeError(f"http {resp.status_code}")

            if resp.status_code != 200:
                raise RuntimeError(f"http {resp.status_code}")

            try:
                return resp.json()
            except ValueError as e:
                last_err = e
                if attempt < self.max_retries:
                    self._log(f"[collector] retry attempt={attempt+1}/{self.max_retries} path={path} reason=invalid_json")
                    self._sleep_backoff(attempt + 1)
                    continue
                raise RuntimeError("invalid JSON") from e

        if last_err:
            raise RuntimeError("request failed") from last_err
        raise RuntimeError("request failed")

    def quote(self, symbol: str) -> Dict[str, Any]:
        return self._get_json("/quote", {"symbol": symbol})

    def stock_symbols(self, exchange: str = "US") -> List[Dict[str, Any]]:
        # Docs: /stock/symbol?exchange=US :contentReference[oaicite:2]{index=2}
        data = self._get_json("/stock/symbol", {"exchange": exchange})
        if not isinstance(data, list):
            raise RuntimeError("Unexpected response from /stock/symbol (expected list).")
        return data

    def company_profile2(self, symbol: str) -> Dict[str, Any]:
        # Docs: /stock/profile2?symbol=AAPL :contentReference[oaicite:3]{index=3}
        data = self._get_json("/stock/profile2", {"symbol": symbol})
        if not isinstance(data, dict):
            raise RuntimeError("Unexpected response from /stock/profile2 (expected dict).")
        return data
