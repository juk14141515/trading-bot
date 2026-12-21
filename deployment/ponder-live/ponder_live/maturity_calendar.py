"""Prepare exchange finality for the curator using one fixed GET-only endpoint.

Not installed by this change. Uses the curator's existing provider credentials.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from .maturity import Calendar, ET, MaturityError


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def refresh(path, key, secret, now, opener=None):
    if not key or not secret:
        raise MaturityError('Exchange-calendar credentials unavailable')
    today = datetime.fromtimestamp(now, ET).date()
    start, end = '2020-01-01', (today + timedelta(days=30)).isoformat()
    query = urllib.parse.urlencode({'start': start, 'end': end})
    request = urllib.request.Request('https://paper-api.alpaca.markets/v2/calendar?' + query,
        headers={'APCA-API-KEY-ID': key, 'APCA-API-SECRET-KEY': secret}, method='GET')
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=15) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError('oversized calendar')
        values = json.loads(raw)
        sessions = []
        for item in values:
            day = item['date']
            opening = datetime.fromisoformat(day + 'T' + item['open']).replace(tzinfo=ET)
            closing = datetime.fromisoformat(day + 'T' + item['close']).replace(tzinfo=ET)
            sessions.append(dict(date=day, open=opening.timestamp(), close=closing.timestamp()))
        payload = dict(schema=1, source='alpaca-calendar', fetched_at=now, start=start, end=end, sessions=sessions)
        calendar = Calendar(payload, now)
    except (OSError, ValueError, KeyError, TypeError):
        raise MaturityError('Exchange-calendar GET failed or response invalid; values omitted') from None
    temporary = str(path) + '.tmp'
    with open(temporary, 'w') as handle:
        json.dump(payload, handle, allow_nan=False)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return calendar
