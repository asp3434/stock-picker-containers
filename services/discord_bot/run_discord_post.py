from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, time as dtime

import discord
import pandas_market_calendars as mcal
import pytz

MT = pytz.timezone("America/Denver")
NYSE = mcal.get_calendar("NYSE")

DB_PATH = os.getenv("DB_PATH", "/data/stocks.sqlite3")
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
DISCORD_CHANNEL_ID = int(os.getenv("DISCORD_CHANNEL_ID", "0"))
MAX_SYMBOLS = int(os.getenv("MAX_SYMBOLS", "10"))


@dataclass
class ScoreRow:
    symbol: str
    score: float
    rsi: float
    price: float
    macd: float


def is_trading_day_mt(now: datetime | None = None) -> bool:
    """NYSE trading day gate (Mon–Fri excluding NYSE holidays)."""
    now = now or datetime.now(tz=MT)
    if now.weekday() >= 5:
        return False
    sched = NYSE.schedule(start_date=now.date(), end_date=now.date())
    return not sched.empty


def is_posting_window_mt(now: datetime | None = None) -> bool:
    """Posting window: 08:30–14:30 Mountain Time (inclusive)."""
    now = now or datetime.now(tz=MT)
    start = dtime(8, 30)
    end = dtime(14, 30)
    return start <= now.time() <= end


def _connect_ro(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("PRAGMA foreign_keys = ON;")
    cur.execute("PRAGMA busy_timeout = 30000;")
    return conn


def _fetch_latest_scored_run(conn: sqlite3.Connection) -> tuple[int, int, int | None]:
    """
    Returns (run_id, ts_utc, scored_at_utc) for the latest scored run.
    """
    row = conn.execute(
        """
        SELECT run_id, ts_utc, scored_at_utc
        FROM runs
        WHERE scored_at_utc IS NOT NULL
        ORDER BY ts_utc DESC
        LIMIT 1
        """
    ).fetchone()
    if not row:
        raise RuntimeError("No scored runs found yet (runs.scored_at_utc is NULL for all runs).")
    return int(row["run_id"]), int(row["ts_utc"]), row["scored_at_utc"]


def _fetch_top_bottom(conn: sqlite3.Connection, run_id: int, n: int) -> tuple[list[ScoreRow], list[ScoreRow]]:
    losers = conn.execute(
        """
        SELECT symbol,
               ROUND(score_total, 2) AS score,
               ROUND(score_rsi, 2)   AS rsi,
               ROUND(score_price, 2) AS price,
               ROUND(score_macd, 2)  AS macd
        FROM scores
        WHERE run_id = ?
        ORDER BY score_total ASC
        LIMIT ?
        """,
        (run_id, n),
    ).fetchall()

    winners = conn.execute(
        """
        SELECT symbol,
               ROUND(score_total, 2) AS score,
               ROUND(score_rsi, 2)   AS rsi,
               ROUND(score_price, 2) AS price,
               ROUND(score_macd, 2)  AS macd
        FROM scores
        WHERE run_id = ?
        ORDER BY score_total DESC
        LIMIT ?
        """,
        (run_id, n),
    ).fetchall()

    def conv(rows) -> list[ScoreRow]:
        out: list[ScoreRow] = []
        for r in rows:
            out.append(
                ScoreRow(
                    symbol=str(r["symbol"]),
                    score=float(r["score"]),
                    rsi=float(r["rsi"]),
                    price=float(r["price"]),
                    macd=float(r["macd"]),
                )
            )
        return out

    return conv(losers), conv(winners)


def _format_table(rows: list[ScoreRow]) -> str:
    """
    Discord-friendly fixed-width table inside a code block.
    """
    header = f"{'SYM':<6} {'SCORE':>7} {'RSI':>7} {'PRICE':>8} {'MACD':>7}"
    lines = [header, "-" * len(header)]
    for r in rows:
        lines.append(f"{r.symbol:<6} {r.score:>7.2f} {r.rsi:>7.2f} {r.price:>8.2f} {r.macd:>7.2f}")
    return "```text\n" + "\n".join(lines) + "\n```"


async def post_to_discord() -> None:
    if not DISCORD_TOKEN:
        raise RuntimeError("DISCORD_TOKEN is not set.")
    if DISCORD_CHANNEL_ID == 0:
        raise RuntimeError("DISCORD_CHANNEL_ID is not set.")

    # Query DB
    conn = _connect_ro(DB_PATH)
    try:
        run_id, ts_utc, scored_at_utc = _fetch_latest_scored_run(conn)
        losers, winners = _fetch_top_bottom(conn, run_id, MAX_SYMBOLS)
    finally:
        conn.close()

    ts_local = datetime.fromtimestamp(ts_utc, tz=pytz.UTC).astimezone(MT)
    scored_local = (
        datetime.fromtimestamp(scored_at_utc, tz=pytz.UTC).astimezone(MT).strftime("%Y-%m-%d %H:%M %Z")
        if scored_at_utc else "n/a"
    )

    embed = discord.Embed(
        title=f"Stock Picker Scores (Run {run_id})",
        description=f"Scored: **{scored_local}**\nRun ts: **{ts_local.strftime('%Y-%m-%d %H:%M %Z')}**",
    )
    embed.add_field(name=f"Bottom {MAX_SYMBOLS} (worst)", value=_format_table(losers), inline=False)
    embed.add_field(name=f"Top {MAX_SYMBOLS} (best)", value=_format_table(winners), inline=False)

    intents = discord.Intents.default()
    client = discord.Client(intents=intents)

    @client.event
    async def on_ready():
        channel = client.get_channel(DISCORD_CHANNEL_ID)
        if channel is None:
            raise RuntimeError(
                f"Could not find channel id={DISCORD_CHANNEL_ID}. "
                "Is the bot in that server and does it have access?"
            )
        now_mt = datetime.now(tz=MT).strftime("%Y-%m-%d %H:%M %Z")
        await channel.send(content=f"📈 **Hourly update** — {now_mt}", embed=embed)
        await client.close()

    await client.start(DISCORD_TOKEN)

def main() -> int:
    now = datetime.now(tz=MT)

    force = os.getenv("FORCE_POST", "0") == "1"
    if force:
        print(f"FORCE_POST=1 set; bypassing day/window gates. now={now.isoformat()}")
    else:
        if not is_trading_day_mt(now):
            print(f"skip: not a NYSE trading day: {now.isoformat()}")
            return 0

        if not is_posting_window_mt(now):
            print(f"skip: outside posting window (08:30–14:30 MT): {now.isoformat()}")
            return 0

    import asyncio
    try:
        asyncio.run(post_to_discord())
        return 0
    except Exception as e:
        print(f"error: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
