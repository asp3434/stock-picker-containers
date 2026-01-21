from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import pandas as pd


@dataclass(frozen=True)
class Timeframe:
    name: str
    rule: str


TIMEFRAMES = [
    Timeframe("1h", "1H"),
    Timeframe("4h", "4H"),
    Timeframe("1d", "1D"),
    Timeframe("3d", "3D"),
    Timeframe("1w", "W-FRI"),
    Timeframe("1m", "M"),
]


def snapshots_to_series(rows) -> pd.Series:
    """
    rows: iterable of sqlite rows with columns ts_utc (epoch seconds), price (float)
    Returns a pandas Series indexed by UTC datetime, values = price.
    """
    if not rows:
        return pd.Series(dtype=float)

    idx = [datetime.fromtimestamp(int(r["ts_utc"]), tz=timezone.utc) for r in rows]
    vals = [float(r["price"]) if r["price"] is not None else None for r in rows]
    s = pd.Series(vals, index=pd.DatetimeIndex(idx))
    s = s.dropna().sort_index()
    return s


def resample_last(s: pd.Series, rule: str) -> pd.Series:
    if s.empty:
        return s
    # "last" close in each period
    out = s.resample(rule).last().dropna()
    return out
