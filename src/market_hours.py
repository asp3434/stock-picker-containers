from __future__ import annotations

from datetime import datetime, time as dtime

import pandas_market_calendars as mcal
import pytz

MT = pytz.timezone("America/Denver")
NYSE = mcal.get_calendar("NYSE")

def is_trading_window_mountain(now: datetime | None = None) -> bool:
    """
    Your desired hours:
      07:30–15:00 Mountain Time, Mon–Fri, excluding NYSE holidays.
    """
    now = now or datetime.now(tz=MT)

    # weekday gate
    if now.weekday() >= 5:
        return False

    # holiday gate via NYSE calendar
    sched = NYSE.schedule(start_date=now.date(), end_date=now.date())
    if sched.empty:
        return False

    # time window gate (inclusive endpoints)
    start = dtime(7, 30)
    end = dtime(15, 0)  # changed from 14:00 to 15:00
    t = now.time()
    return start <= t <= end
