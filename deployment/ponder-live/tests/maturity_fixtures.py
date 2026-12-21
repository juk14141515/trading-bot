"""Synthetic weekday calendars for consumer tests; not exchange data."""
import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from ponder_live.maturity import Calendar


def calendar(now=None):
    now = time.time() if now is None else now
    days = []
    d = date(2025, 1, 1)
    while d <= date(2028, 1, 7):
        if d.weekday() < 5:
            days.append(dict(date=d.isoformat(),
                open=datetime.fromisoformat(d.isoformat()+'T09:30:00').replace(tzinfo=ZoneInfo('America/New_York')).timestamp(),
                close=datetime.fromisoformat(d.isoformat()+'T16:00:00').replace(tzinfo=ZoneInfo('America/New_York')).timestamp()))
        d += timedelta(days=1)
    payload=dict(schema=1, source='alpaca-calendar', fetched_at=now, start='2025-01-01', end='2028-01-07', sessions=days)
    return payload, Calendar(payload, now)


def seed(root, now=None):
    payload, cal = calendar(now)
    path = Path(root)/'research'/'calendar.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))
    return cal


def stamp(row, cal):
    row = dict(row)
    horizon = cal.horizon(row['session'])
    row.update(maturity_version=1, horizon_end=horizon[-1], outcome_observed_at=cal.now-10, calendar_digest=cal.digest)
    return row
