from __future__ import annotations

import json
import sqlite3
import time
from typing import Dict, Optional, Tuple

import numpy as np

from .db import connect, get_db_path
from .series import TIMEFRAMES, snapshots_to_series, resample_last
from .indicators import rsi as rsi_func, ema as ema_func


def _log(msg: str) -> None:
    print(msg, flush=True)


# -----------------------------
# Weight ordering (heaviest -> lightest)
# -----------------------------
# Your order:
# RSI 1d, RSI 4h, RSI 3d, RSI 1w, RSI 1h, RSI 1m,
# MACD 1d, MACD 3d, MACD 1w,
# Price change,
# MACD 4h, MACD 1h, MACD 1m

WEIGHT_ORDER = [
    ("rsi", "1d"),
    ("rsi", "4h"),
    ("rsi", "3d"),
    ("rsi", "1w"),
    ("rsi", "1h"),
    ("rsi", "1m"),
    ("macd", "1d"),
    ("macd", "3d"),
    ("macd", "1w"),
    ("price", None),
    ("macd", "4h"),
    ("macd", "1h"),
    ("macd", "1m"),
]

# Convert ordering into numeric weights. Higher rank => higher weight.
# Simple descending ladder: top gets N, next N-1, ..., last gets 1.
_COMPONENT_WEIGHTS: Dict[str, float] = {}
for idx, (kind, tf) in enumerate(WEIGHT_ORDER):
    key = f"{kind}:{tf}" if tf is not None else "price"
    _COMPONENT_WEIGHTS[key] = float(len(WEIGHT_ORDER) - idx)

TOTAL_WEIGHT_DENOM = float(sum(_COMPONENT_WEIGHTS.values()))


# -----------------------------
# RSI shaping
# -----------------------------
RSI_MILD = 20.0   # magnitude at 30/70
RSI_MAX = 100.0   # magnitude at 0/100

RSI_TARGET_PERIOD = 14
RSI_MIN_PERIOD = 5  # if fewer than (RSI_MIN_PERIOD+1) closes, skip RSI for that TF


# -----------------------------
# Price scoring
# -----------------------------
PRICE_DEADZONE_PCT = 1.0
PRICE_MAX_PCT = 10.0

PRICE_BUCKET_MULT = [
    (5.0, 10.0, 1.00),
    (3.0, 5.0, 0.75),
    (1.0, 3.0, 0.50),
]


# -----------------------------
# MACD scoring
# -----------------------------
MACD_STRONG = 60.0
MACD_WEAK = 20.0

MACD_STD = (12, 26, 9)
MACD_SHORT = (6, 13, 5)  # used when there isn't enough data for standard


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def rsi_subscore(rsi_val: Optional[float]) -> Optional[float]:
    """
    Piecewise mapping to [-100, 100]:
      - RSI <= 30: +20 at 30 -> +100 at 0
      - 30..50: +20 at 30 -> 0 at 50
      - 50..70: 0 at 50 -> -20 at 70
      - >=70: -20 at 70 -> -100 at 100
    """
    if rsi_val is None:
        return None
    r = float(rsi_val)

    if r <= 30.0:
        rr = clamp(r, 0.0, 30.0)
        return RSI_MILD + (30.0 - rr) * (RSI_MAX - RSI_MILD) / 30.0

    if r < 50.0:
        rr = clamp(r, 30.0, 50.0)
        return RSI_MILD * (50.0 - rr) / 20.0

    if r < 70.0:
        rr = clamp(r, 50.0, 70.0)
        return -RSI_MILD * (rr - 50.0) / 20.0

    rr = clamp(r, 70.0, 100.0)
    return -RSI_MILD - (rr - 70.0) * (RSI_MAX - RSI_MILD) / 30.0


def price_score_from_daily_pct(daily_pct: Optional[float]) -> float:
    """
    Contrarian price score in [-100, 100]:
      - abs(pct) < 1% => 0
      - 1%..10% => linear scaling 0..100
      - >=10% => 100 (cap)
    bucket multipliers:
      - 1-3%: 0.50
      - 3-5%: 0.75
      - 5-10%: 1.00
    sign:
      - daily_pct < 0 (down) => positive score
      - daily_pct > 0 (up) => negative score
    """
    if daily_pct is None:
        return 0.0

    p = float(daily_pct)
    a = abs(p)

    if a < PRICE_DEADZONE_PCT:
        return 0.0

    a_cap = min(a, PRICE_MAX_PCT)
    base = (a_cap - PRICE_DEADZONE_PCT) / (PRICE_MAX_PCT - PRICE_DEADZONE_PCT)
    base = clamp(base, 0.0, 1.0)
    mag = base * 100.0

    mult = 0.0
    for lo, hi, m in PRICE_BUCKET_MULT:
        if a >= lo and a < hi:
            mult = m
            break

    if a >= PRICE_MAX_PCT:
        mult = 1.0
        mag = 100.0

    if mult <= 0.0:
        mult = 0.50

    out = mag * mult

    # Contrarian sign
    if p < 0:
        return +out
    if p > 0:
        return -out
    return 0.0


def _macd_hist_series(closes: np.ndarray, fast: int, slow: int, signal: int) -> Optional[np.ndarray]:
    closes = closes.astype(float)
    if len(closes) < slow + signal + 1:
        return None
    fast_ema = ema_func(closes, fast)
    slow_ema = ema_func(closes, slow)
    macd = fast_ema - slow_ema
    sig = ema_func(macd, signal)
    hist = macd - sig
    return hist


def macd_subscore_from_series(closes: np.ndarray) -> Tuple[Optional[float], Optional[Dict[str, int]]]:
    """
    MACD histogram scoring per your rules using last vs previous candle in this timeframe.
    Uses standard params if possible, else short params if possible.
    """
    if closes is None:
        return None, None
    closes = closes.astype(float)
    if len(closes) < 2:
        return None, None

    fast, slow, sig = MACD_STD
    hist = _macd_hist_series(closes, fast, slow, sig)
    params_used = {"fast": fast, "slow": slow, "signal": sig, "mode": "standard"}

    if hist is None:
        fast, slow, sig = MACD_SHORT
        hist = _macd_hist_series(closes, fast, slow, sig)
        params_used = {"fast": fast, "slow": slow, "signal": sig, "mode": "short"}

    if hist is None or len(hist) < 2:
        return None, None

    mh_now = float(hist[-1])
    mh_prev = float(hist[-2])

    if mh_now < 0.0:
        if mh_now > mh_prev:
            return MACD_STRONG, params_used
        return -MACD_WEAK, params_used

    if mh_now > 0.0:
        if mh_now > mh_prev:
            return MACD_WEAK, params_used
        return -MACD_STRONG, params_used

    if mh_now > mh_prev:
        return MACD_WEAK, params_used
    if mh_now < mh_prev:
        return -MACD_WEAK, params_used
    return 0.0, params_used


def _get_next_run_to_score(conn: sqlite3.Connection):
    cur = conn.cursor()
    row = cur.execute(
        """
        SELECT run_id, ts_utc
        FROM runs
        WHERE status IN ('completed','completed_with_errors')
          AND analyzed_at_utc IS NOT NULL
          AND scored_at_utc IS NULL
        ORDER BY ts_utc ASC
        LIMIT 1
        """
    ).fetchone()
    return row


def _load_universe(conn: sqlite3.Connection) -> list[str]:
    cur = conn.cursor()
    rows = cur.execute("SELECT symbol FROM universe ORDER BY symbol").fetchall()
    return [r["symbol"] for r in rows]


def _load_daily_pct(conn: sqlite3.Connection, run_id: int, symbol: str) -> Optional[float]:
    cur = conn.cursor()
    row = cur.execute(
        """
        SELECT daily_pct
        FROM snapshots
        WHERE run_id = ?
          AND symbol = ?
        """,
        (run_id, symbol),
    ).fetchone()
    if not row:
        return None
    v = row["daily_pct"]
    return None if v is None else float(v)


def _load_history(conn: sqlite3.Connection, symbol: str, ts_utc: int, max_points: int = 4000):
    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT ts_utc, price
        FROM snapshots
        WHERE symbol = ?
          AND ts_utc <= ?
          AND price IS NOT NULL
        ORDER BY ts_utc ASC
        LIMIT ?
        """,
        (symbol, ts_utc, max_points),
    ).fetchall()
    return rows


def _compute_total_from_components(components: Dict[str, float]) -> float:
    """
    components keys:
      - "price"
      - "rsi:<tf>"
      - "macd:<tf>"
    Missing components contribute 0.
    """
    num = 0.0
    for key, w in _COMPONENT_WEIGHTS.items():
        num += w * float(components.get(key, 0.0))
    total = num / TOTAL_WEIGHT_DENOM if TOTAL_WEIGHT_DENOM > 0 else 0.0
    return clamp(total, -100.0, 100.0)


def main() -> int:
    db_path = get_db_path()
    conn = connect(db_path)

    run = _get_next_run_to_score(conn)
    if not run:
        _log("[scorer] no pending runs")
        return 0

    run_id = int(run["run_id"])
    ts_utc = int(run["ts_utc"])
    _log(f"[scorer] scoring run_id={run_id} ts_utc={ts_utc}")

    symbols = _load_universe(conn)
    if not symbols:
        _log("[scorer] universe is empty")
        return 2

    # For safety: confirm timeframe names exist
    tf_names = {tf.name for tf in TIMEFRAMES}
    for kind, tf in WEIGHT_ORDER:
        if kind in ("rsi", "macd") and tf is not None and tf not in tf_names:
            _log(f"[scorer] WARNING WEIGHT_ORDER references timeframe '{tf}' not in TIMEFRAMES.")

    cur = conn.cursor()
    written = 0

    for i, symbol in enumerate(symbols, start=1):
        daily_pct = _load_daily_pct(conn, run_id, symbol)
        hist_rows = _load_history(conn, symbol, ts_utc)
        s = snapshots_to_series(hist_rows)

        components: Dict[str, float] = {}
        details: Dict[str, object] = {}

        # Price component
        price_comp = price_score_from_daily_pct(daily_pct)
        components["price"] = float(price_comp)

        # RSI + MACD per timeframe
        rsi_period_used: Dict[str, int] = {}
        macd_params_used: Dict[str, Dict[str, int]] = {}

        rsi_parts: Dict[str, float] = {}
        macd_parts: Dict[str, float] = {}

        for tf in TIMEFRAMES:
            tf_name = tf.name
            rs = resample_last(s, tf.rule)
            if rs.empty:
                continue

            closes = rs.values.astype(float)

            # RSI
            if len(closes) >= RSI_MIN_PERIOD + 1:
                period = min(RSI_TARGET_PERIOD, len(closes) - 1)
                rsi_period_used[tf_name] = int(period)
                rv = rsi_func(closes, period=period)
                rs_score = rsi_subscore(rv)
                if rs_score is not None:
                    key = f"rsi:{tf_name}"
                    components[key] = float(rs_score)
                    rsi_parts[tf_name] = float(rs_score)

            # MACD
            ms, params = macd_subscore_from_series(closes)
            if ms is not None:
                key = f"macd:{tf_name}"
                components[key] = float(ms)
                macd_parts[tf_name] = float(ms)
                if params is not None:
                    macd_params_used[tf_name] = params

        # Compute overall total using your ranked weights
        total = _compute_total_from_components(components)

        # For reporting columns: aggregate RSI and MACD using the SAME ranked weights within their groups
        # (purely informational; total uses the 13-component weighting above)
        def _group_weighted(group_prefix: str) -> float:
            num = 0.0
            den = 0.0
            for key, w in _COMPONENT_WEIGHTS.items():
                if key.startswith(group_prefix):
                    den += w
                    num += w * float(components.get(key, 0.0))
            return (num / den) if den > 0 else 0.0

        score_rsi = _group_weighted("rsi:")
        score_macd = _group_weighted("macd:")
        score_price = float(components.get("price", 0.0))

        details = {
            "component_weights": _COMPONENT_WEIGHTS,
            "components_used": components,
            "daily_pct": daily_pct,
            "rsi_period_used": rsi_period_used,
            "macd_params_used": macd_params_used,
            "rsi_parts": rsi_parts,
            "macd_parts": macd_parts,
            "weight_order": WEIGHT_ORDER,
        }

        cur.execute(
            """
            INSERT OR REPLACE INTO scores(run_id, ts_utc, symbol, score_total, score_rsi, score_price, score_macd, details_json)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                run_id,
                ts_utc,
                symbol,
                float(total),
                float(score_rsi),
                float(score_price),
                float(score_macd),
                json.dumps(details, separators=(",", ":")),
            ),
        )
        written += 1

        if i % 25 == 0 or i == len(symbols):
            _log(f"[scorer] progress {i}/{len(symbols)} scores_written={written}")

    conn.commit()
    cur.execute("UPDATE runs SET scored_at_utc=? WHERE run_id=?", (int(time.time()), run_id))
    conn.commit()

    _log(f"[scorer] finished run_id={run_id} scores_written={written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
