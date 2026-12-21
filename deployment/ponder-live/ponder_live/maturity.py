"""Exchange-session finality for research evidence; no network or trading operations.

A calendar is an independently fetched, bounded broker calendar, never inferred from
price bars. Legacy event rows must be rebuilt before they can become evidence.
"""
import hashlib
import json
import math
from datetime import date, datetime
from bisect import bisect_right
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
PUBLICATION_BUFFER = 7200
MAX_CALENDAR_AGE = 72 * 3600
FIELDS = ['maturity_version', 'horizon_end', 'outcome_observed_at', 'calendar_digest']


class MaturityError(ValueError):
    pass


def finite(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError, OverflowError):
        return None


def iso_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError('noncanonical date')
    return value


class Calendar:
    def __init__(self, payload, now):
        try:
            now, fetched = finite(now), finite(payload['fetched_at'])
            if now is None or fetched is None or not -300 <= now - fetched <= MAX_CALENDAR_AGE:
                raise ValueError('calendar stale or future')
            if payload['schema'] != 1 or payload['source'] != 'alpaca-calendar':
                raise ValueError('calendar schema/source')
            start, end = iso_date(payload['start']), iso_date(payload['end'])
            today = datetime.fromtimestamp(now, ET).date().isoformat()
            if not start <= today <= end:
                raise ValueError('calendar coverage excludes observation date')
            records = payload['sessions']
            if not isinstance(records, list) or not 1 <= len(records) <= 20000:
                raise ValueError('calendar size')
            previous, checked = '', []
            for row in records:
                day = iso_date(row['date'])
                opening, closing = finite(row['open']), finite(row['close'])
                if opening is None or closing is None or not 0 < closing - opening <= 8 * 3600:
                    raise ValueError('calendar hours')
                if not start <= day <= end or day <= previous or date.fromisoformat(day).weekday() >= 5:
                    raise ValueError('calendar dates')
                if any(datetime.fromtimestamp(t, ET).date().isoformat() != day for t in (opening, closing)):
                    raise ValueError('calendar timezone/date mismatch')
                checked.append({'date': day, 'open': opening, 'close': closing})
                previous = day
            if checked[0]['date'] > start and (date.fromisoformat(checked[0]['date']) - date.fromisoformat(start)).days > 7:
                raise ValueError('calendar leading coverage gap')
            if (date.fromisoformat(end) - date.fromisoformat(checked[-1]['date'])).days > 7:
                raise ValueError('calendar trailing coverage gap')
            if any((date.fromisoformat(b['date']) - date.fromisoformat(a['date'])).days > 7 for a, b in zip(checked, checked[1:])):
                raise ValueError('calendar unexplained gap')
        except (KeyError, TypeError, ValueError, OverflowError, OSError) as error:
            raise MaturityError('Invalid or unavailable exchange calendar: ' + str(error)) from None
        self.now, self.fetched_at, self.start, self.end = now, fetched, start, end
        self.records = {r['date']: r for r in checked}
        self.sessions = list(self.records)
        self.index = {d: i for i, d in enumerate(self.sessions)}
        self.ready_at = [r['close'] + PUBLICATION_BUFFER for r in checked]
        self.digest = hashlib.sha256(json.dumps([start, end, checked], sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    @classmethod
    def load(cls, path, now):
        try:
            raw = Path(path).read_bytes()
            if len(raw) > 2_000_000:
                raise ValueError('calendar oversized')
            return cls(json.loads(raw), now)
        except (OSError, ValueError, TypeError) as error:
            raise MaturityError(str(error)) from None

    def completed_through(self, observed_at=None):
        observed = self.now if observed_at is None else finite(observed_at)
        if observed is None or observed > self.now + 1:
            return ''
        index = bisect_right(self.ready_at, observed) - 1
        return self.sessions[index] if index >= 0 else ''

    def horizon(self, session):
        index = self.index.get(session)
        return self.sessions[index + 1:index + 6] if index is not None else []

    def attest(self, row, bars, observed_at):
        horizon = self.horizon(row.get('session'))
        observed = finite(observed_at)
        if len(horizon) != 5 or observed is None or observed > self.now + 1:
            return {}
        if horizon[-1] > self.completed_through(observed):
            return {}
        if any(not valid_bar(bars.get(d)) for d in horizon):
            return {}
        if any(finite(row.get(k)) is None or abs(float(row[k])) >= 1000 for k in ('ret_5d', 'bracket_5d')):
            return {}
        return dict(maturity_version=1, horizon_end=horizon[-1], outcome_observed_at=observed, calendar_digest=self.digest)

    def accepts(self, row):
        horizon = self.horizon(row.get('session'))
        observed = finite(row.get('outcome_observed_at'))
        return (str(row.get('valid')) == '1' and str(row.get('maturity_version')) == '1'
                and row.get('calendar_digest') == self.digest and len(horizon) == 5
                and row.get('horizon_end') == horizon[-1] and observed is not None
                and observed <= self.now + 1 and horizon[-1] <= self.completed_through(observed)
                and all(finite(row.get(k)) is not None and abs(float(row[k])) < 1000 for k in ('ret_5d', 'bracket_5d')))


def valid_bar(bar):
    if not isinstance(bar, dict):
        return False
    if any(type(bar.get(k)) not in (int, float) for k in ('o', 'h', 'l', 'c')):
        return False
    values = [finite(bar.get(k)) for k in ('o', 'h', 'l', 'c')]
    if any(v is None for v in values):
        return False
    o, h, l, c = values
    return 0 < l <= min(o, c) <= max(o, c) <= h
