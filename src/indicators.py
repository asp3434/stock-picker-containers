from __future__ import annotations

from typing import Optional, Tuple, Dict

import numpy as np


def rsi(closes: np.ndarray, period: int = 14) -> Optional[float]:
    """
    Wilder RSI. Returns RSI for the final point.
    Requires at least period+1 closes.
    """
    if closes is None or len(closes) < period + 1:
        return None

    deltas = np.diff(closes.astype(float))
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)

    avg_gain = np.mean(gains[:period])
    avg_loss = np.mean(losses[:period])

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100.0 - (100.0 / (1.0 + rs)))


def ema(values: np.ndarray, span: int) -> np.ndarray:
    values = values.astype(float)
    if len(values) == 0:
        return values
    alpha = 2.0 / (span + 1.0)
    out = np.empty_like(values, dtype=float)
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = alpha * values[i] + (1 - alpha) * out[i - 1]
    return out


def macd_histogram(
    closes: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9
) -> Optional[float]:
    """
    MACD histogram (MACD - signal) at the final point.
    Requires at least slow + signal + 1 closes.
    """
    if closes is None or len(closes) < slow + signal + 1:
        return None

    fast_ema = ema(closes, fast)
    slow_ema = ema(closes, slow)
    macd = fast_ema - slow_ema
    sig = ema(macd, signal)
    hist = macd - sig
    return float(hist[-1])


def macd_histogram_adaptive(closes: np.ndarray) -> Tuple[Optional[float], Optional[str]]:
    """
    "Official when possible":
      - Use standard MACD histogram 12/26/9 if enough candles exist.
      - Else, use a shorter MACD histogram 6/13/5 if enough candles exist.
      - Else return None.

    Returns (hist_value, mode_string) where mode_string is "standard" or "short".
    """
    if closes is None:
        return None, None

    n = len(closes)

    # Standard requires slow + signal + 1 = 26 + 9 + 1 = 36
    if n >= 36:
        return macd_histogram(closes, fast=12, slow=26, signal=9), "standard"

    # Short requires 13 + 5 + 1 = 19
    if n >= 19:
        return macd_histogram(closes, fast=6, slow=13, signal=5), "short"

    return None, None
