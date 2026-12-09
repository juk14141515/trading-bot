"""Fixed-host historical market-data import, separate from the offline lab."""

from datetime import date, datetime, time, timezone
import json
import re
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def normalize_daily(symbol, raw_bars, sessions, now=None):
    now = now or datetime.now(timezone.utc)
    if not re.fullmatch(r"[A-Z][A-Z0-9.]{0,9}", symbol):
        raise ValueError("Invalid equity symbol")
    calendar, bars, seen = {}, [], set()
    zone = ZoneInfo("America/New_York")
    for session in sessions:
        day = date.fromisoformat(session["date"])
        if day in calendar:
            raise ValueError("Duplicate calendar session")
        calendar[day] = session
    for row in raw_bars:
        anchor = datetime.fromisoformat(row["t"].replace("Z", "+00:00"))
        if anchor.tzinfo is None:
            raise ValueError("Market-data timestamp must be aware")
        day = anchor.astimezone(zone).date()
        if day in seen or day not in calendar:
            raise ValueError("Duplicate bar or missing exchange calendar")
        seen.add(day)
        session = calendar[day]
        opening = datetime.combine(day, time.fromisoformat(session["open"]), zone).astimezone(timezone.utc)
        closing = datetime.combine(day, time.fromisoformat(session["close"]), zone).astimezone(timezone.utc)
        if not opening < closing:
            raise ValueError("Invalid calendar session")
        if closing > now:
            continue
        bars.append({"open_time": opening.isoformat(), "close_time": closing.isoformat(),
                     "available_at": closing.isoformat(),
                     "open": row["o"], "high": row["h"], "low": row["l"], "close": row["c"]})
    bars.sort(key=lambda row: row["open_time"])
    return {"schema": 1, "symbol": symbol, "provider": "alpaca", "feed": "iex",
            "adjustment": "raw", "availability_basis": "historical_bar_close_assumption", "bars": bars}


def collect_daily(headers, symbols, start, end, *, calendar_endpoint):
    if calendar_endpoint != "https://paper-api.alpaca.markets":
        raise ValueError("This import requires the already verified paper calendar connection")
    if not isinstance(symbols, list) or not 1 <= len(symbols) <= 3 or len(set(symbols)) != len(symbols) or any(not re.fullmatch(r"[A-Z][A-Z0-9.]{0,9}", symbol) for symbol in symbols):
        raise ValueError("One to three unique equity symbols required")
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if not 0 < (last - first).days <= 1100 or last > datetime.now(timezone.utc).date():
        raise ValueError("Bounded completed historical date range required")
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def read(url):
        with opener.open(Request(url, headers=headers, method="GET"), timeout=15) as response:
            body = response.read(4_000_001)
        if len(body) > 4_000_000:
            raise ValueError("Market-data response too large")
        return json.loads(body)

    calendar = read(calendar_endpoint + "/v2/calendar?" + urlencode({"start": start, "end": end}))
    if not isinstance(calendar, list) or len(calendar) > 1000:
        raise ValueError("Incomplete or unexpected exchange calendar")
    collected = {symbol: [] for symbol in symbols}
    page_token, seen_tokens = None, set()
    for page in range(6):
        arguments = {"symbols": ",".join(symbols), "timeframe": "1Day", "start": start + "T00:00:00Z",
                     "end": end + "T23:59:59Z", "limit": 1000, "feed": "iex", "adjustment": "raw", "sort": "asc"}
        if page_token:
            arguments["page_token"] = page_token
        payload = read("https://data.alpaca.markets/v2/stocks/bars?" + urlencode(arguments))
        data = payload.get("bars")
        if not isinstance(data, dict) or set(data) - set(symbols):
            raise ValueError("Unexpected market-data symbols")
        for symbol, rows in data.items():
            if not isinstance(rows, list) or len(rows) > 1000:
                raise ValueError("Unexpected market-data page")
            collected[symbol].extend(rows)
        page_token = payload.get("next_page_token")
        if not page_token:
            return [normalize_daily(symbol, collected[symbol], calendar) for symbol in symbols]
        if not isinstance(page_token, str) or len(page_token) > 2048 or page_token in seen_tokens:
            raise ValueError("Pagination did not advance")
        seen_tokens.add(page_token)
    raise ValueError("Historical pagination bound exceeded; no partial dataset published")
