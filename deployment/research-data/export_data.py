import hashlib
import json
import os
import math
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


SYMBOLS = ('SPY', 'QQQ', 'IWM', 'DIA', 'XLK', 'XLF', 'XLE', 'XLV', 'TLT', 'GLD', 'NVDA', 'AMD', 'AAPL', 'MSFT', 'TSLA', 'META')
STORE = Path('/srv/ponder-research-data')
EASTERN = ZoneInfo('America/New_York')


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(encoded(value))
    temporary.chmod(0o640)
    temporary.replace(path)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, newurl):
        return None


class Api:
    def __init__(self):
        from dotenv import dotenv_values
        values = {**dotenv_values('/home/ubuntu/trading-bot/.env'), **os.environ}
        key = next((values.get(name) for name in ('APCA_API_KEY_ID', 'ALPACA_API_KEY', 'ALPACA_KEY') if values.get(name)), None)
        secret = next((values.get(name) for name in ('APCA_API_SECRET_KEY', 'ALPACA_SECRET_KEY', 'ALPACA_SECRET') if values.get(name)), None)
        if not key or not secret:
            raise ValueError('Existing provider credentials unavailable; values omitted')
        self.headers = {'APCA-API-KEY-ID': key, 'APCA-API-SECRET-KEY': secret}

    def get(self, url, params):
        if not (url.startswith('https://data.alpaca.markets/v2/stocks/') or url == 'https://paper-api.alpaca.markets/v2/calendar'):
            raise ValueError('Endpoint is outside the read-only data allowlist')
        request = urllib.request.Request(url + '?' + urllib.parse.urlencode(params), headers=self.headers, method='GET')
        for attempt in range(2):
            try:
                with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
                    raw = response.read(8_000_001)
                if len(raw) > 8_000_000:
                    raise ValueError('Provider response exceeds data size limit')
                return json.loads(raw)
            except urllib.error.HTTPError as error:
                code = error.code
                error.close()
                if code == 429 and attempt == 0:
                    time.sleep(10)
                    continue
                raise ValueError('Provider HTTP ' + str(code) + '; response omitted') from None
            except urllib.error.URLError:
                raise ValueError('Provider connection unavailable; details omitted') from None


def calendar(api, today):
    values = api.get('https://paper-api.alpaca.markets/v2/calendar',
                     {'start': (today - timedelta(days=10)).isoformat(), 'end': (today + timedelta(days=15)).isoformat()})
    sessions = []
    for item in values:
        opening = datetime.fromisoformat(item['date'] + 'T' + item['open']).replace(tzinfo=EASTERN)
        closing = datetime.fromisoformat(item['date'] + 'T' + item['close']).replace(tzinfo=EASTERN)
        sessions.append({'date': item['date'], 'open': opening.timestamp(), 'close': closing.timestamp()})
    return sessions


def completed_session(sessions, now):
    eligible = [session for session in sessions if session['close'] + 7200 <= now]
    if not eligible:
        raise ValueError('No completed session past the two-hour publication buffer')
    return max(eligible, key=lambda item: item['close'])['date']


def fetch_bars(api, symbol, feed, end_date):
    end = datetime.fromisoformat(end_date).replace(tzinfo=EASTERN) + timedelta(days=1)
    payload = api.get(f'https://data.alpaca.markets/v2/stocks/{symbol}/bars',
                      {'timeframe': '1Day', 'start': '2020-01-01T00:00:00Z', 'end': end.isoformat(),
                       'feed': feed, 'adjustment': 'split', 'limit': 10000, 'sort': 'asc'})
    if payload.get('next_page_token'):
        raise ValueError('Unexpected daily-bar pagination; publication withheld')
    bars = []
    seen = set()
    previous_stamp = None
    for item in payload.get('bars') or []:
        stamp = datetime.fromisoformat(item['t'].replace('Z', '+00:00'))
        if stamp.astimezone(EASTERN).date().isoformat() > end_date:
            continue
        if item['t'] in seen:
            raise ValueError('Duplicate bar timestamp')
        if previous_stamp and (stamp <= previous_stamp or (stamp - previous_stamp).days > 10):
            raise ValueError('Out-of-order bars or unexplained historical gap')
        previous_stamp = stamp
        seen.add(item['t'])
        bar = {'timestamp': item['t'], **{name: item[key] for name, key in (('open', 'o'), ('high', 'h'), ('low', 'l'), ('close', 'c'), ('volume', 'v'))}}
        if any(type(bar[name]) not in (int, float) or not math.isfinite(bar[name]) for name in ('open', 'high', 'low', 'close', 'volume')) or bar['volume'] < 0:
            raise ValueError('Invalid finite OHLCV values')
        if not (bar['low'] > 0 and bar['low'] <= min(bar['open'], bar['close']) <= max(bar['open'], bar['close']) <= bar['high']):
            raise ValueError('Invalid OHLC bar')
        bars.append(bar)
    if not 450 <= len(bars) <= 10000:
        raise ValueError('Insufficient or oversized daily history')
    if datetime.fromisoformat(bars[-1]['timestamp'].replace('Z', '+00:00')).astimezone(EASTERN).date().isoformat() != end_date:
        raise ValueError('Latest completed daily session is missing')
    return bars


def metadata(symbol, feed, end_date):
    return {'kind': 'historical', 'source': f'Alpaca {feed} completed daily bars through {end_date}',
            'source_url': 'https://docs.alpaca.markets/us/reference/stockbars',
            'license_note': 'Existing authenticated data entitlement; personal research only; no redistribution; provider terms apply.',
            'symbol': symbol, 'timezone': 'UTC', 'interval': '1Day', 'adjustment': 'split',
            'selection_note': 'Retrospective fixed research universe, selected in 2026; not survivorship-free. Split-adjusted, dividends not cash-accounted. '
                              + ('Consolidated SIP bars.' if feed == 'sip' else 'IEX single-exchange bars; volume is not market-wide.')}


def calendar_coverage(bars, expected_dates, end_date):
    observed = [datetime.fromisoformat(bar['timestamp'].replace('Z', '+00:00')).astimezone(EASTERN).date().isoformat() for bar in bars]
    expected = set(expected_dates)
    if not observed or not expected or len(observed) != len(set(observed)) or observed != sorted(observed):
        raise ValueError('Invalid or duplicate exchange-session dates; dataset withheld')
    first = observed[0]
    required = {stamp for stamp in expected if first <= stamp <= end_date}
    if observed[-1] != end_date or end_date not in expected or set(observed) != required:
        raise ValueError('Exchange-calendar session coverage mismatch within available history; dataset withheld')
    return {'calendar_sessions_checked': len(required), 'first_available_session': first,
            'requested_first_session': min(expected),
            'unavailable_leading_sessions': sum(stamp < first for stamp in expected)}


def publish():
    os.umask(0o027)
    now = time.time()
    today = datetime.now(EASTERN).date()
    path = STORE / 'manifest.json'
    previous = json.loads(path.read_text()) if path.exists() else {}
    api = Api()
    if previous.get('calendar_date') != today.isoformat():
        sessions = calendar(api, today)
    else:
        sessions = previous['sessions']
    end_date = completed_session(sessions, now)
    manifest = {**previous, 'schema': 1, 'generated_at': now, 'calendar_date': today.isoformat(), 'sessions': sessions,
                'universe': list(SYMBOLS), 'coverage_gaps': ['No earnings-event, fundamental, news, options or order-book dataset connected.',
                'Crypto, futures and delisted/point-in-time universes are not covered.',
                'Daily bars are split-adjusted; no dividend cash accounting or calibrated execution costs.']}
    phoenix = datetime.now(timezone(timedelta(hours=-7)))
    revision_check = phoenix.weekday() >= 5 and 9 <= phoenix.hour < 12 and now - previous.get('daily_fetched_at', 0) > 72000
    refresh = previous.get('daily_asof') != end_date or not previous.get('datasets') or revision_check or previous.get('quality_schema') != 2
    datasets = previous.get('datasets', [])
    if refresh:
        history_calendar = api.get('https://paper-api.alpaca.markets/v2/calendar', {'start': '2020-01-01', 'end': end_date})
        expected_dates = {item['date'] for item in history_calendar}
        feed = 'sip'
        try:
            first = fetch_bars(api, SYMBOLS[0], feed, end_date)
        except ValueError as error:
            if 'HTTP 403' not in str(error) and 'HTTP 422' not in str(error):
                raise
            feed = 'iex'
            first = fetch_bars(api, SYMBOLS[0], feed, end_date)
        datasets = []
        failures = []
        for symbol in SYMBOLS:
            try:
                bars = first if symbol == SYMBOLS[0] else fetch_bars(api, symbol, feed, end_date)
                coverage = calendar_coverage(bars, expected_dates, end_date)
                dataset = {'metadata': metadata(symbol, feed, end_date), 'bars': bars}
                dataset['metadata']['selection_note'] += (' Coverage starts ' + coverage['first_available_session']
                    + '; ' + str(coverage['unavailable_leading_sessions'])
                    + ' requested leading sessions unavailable and excluded, not fabricated. All sessions within the published interval checked.')
                identifier = hashlib.sha256(encoded(dataset)).hexdigest()
                target = STORE / (identifier + '.json')
                if not target.exists():
                    save(target, dataset)
                datasets.append({'id': identifier, 'symbol': symbol, 'bars': len(bars), 'pages': (len(bars) + 199) // 200,
                                 'feed': feed, 'last_session': end_date, 'first_bar': bars[0]['timestamp'], 'last_bar': bars[-1]['timestamp'],
                                 **coverage})
            except (ValueError, KeyError, TypeError) as error:
                failures.append({'symbol': symbol, 'reason': str(error)[:140]})
            time.sleep(1)
        manifest.update({'daily_feed': feed, 'datasets': datasets, 'daily_asof': end_date, 'daily_fetched_at': now, 'quality_failures': failures, 'quality_schema': 2})
        if failures:
            manifest['daily_asof'] = None
    if any(item.get('unavailable_leading_sessions', 0) for item in datasets):
        manifest['coverage_gaps'].append('Some requested leading history is unavailable; each published dataset records its first available session and excluded leading-session count. No gaps inside the published interval are accepted.')
    active = any(item['open'] - 5400 <= now <= item['close'] + 3600 for item in sessions)
    if active or not previous.get('snapshots'):
        feed = 'sip'
        try:
            raw = api.get('https://data.alpaca.markets/v2/stocks/snapshots', {'symbols': ','.join(SYMBOLS), 'feed': feed})
        except ValueError as error:
            if 'HTTP 403' not in str(error) and 'HTTP 422' not in str(error):
                raise
            feed = 'iex'
            raw = api.get('https://data.alpaca.markets/v2/stocks/snapshots', {'symbols': ','.join(SYMBOLS), 'feed': feed})
        snapshots = []
        for symbol in SYMBOLS:
            value = raw.get(symbol) or {}
            trade = value.get('latestTrade') or {}
            quote = value.get('latestQuote') or {}
            snapshots.append({'symbol': symbol, 'last': trade.get('p'), 'trade_at': trade.get('t'),
                              'bid': quote.get('bp'), 'ask': quote.get('ap'), 'quote_at': quote.get('t')})
        manifest.update({'snapshot_feed': feed, 'snapshots': snapshots, 'snapshots_received_at': now,
                         'snapshot_market_active': active})
    manifest['snapshot_market_active'] = active
    try:
        import importlib.util
        specification = importlib.util.spec_from_file_location('research_builtin_scanner', Path(__file__).with_name('builtin_scanner.py'))
        module = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(module)
        if not manifest.get('daily_asof'):
            raise ValueError('Complete daily publication required for scanner')
        manifest['builtin_scanner'] = module.scan(STORE, datasets, manifest['daily_asof'])
    except Exception:
        manifest['builtin_scanner'] = {'status': 'unavailable: scanner validation or source review required', 'ranked': []}
    save(path, manifest)
    print(json.dumps({'published': len(datasets), 'daily_asof': manifest.get('daily_asof'),
                      'daily_feed': manifest.get('daily_feed'), 'snapshot_feed': manifest.get('snapshot_feed'), 'failures': len(manifest.get('quality_failures', []))}))


if __name__ == '__main__':
    try:
        publish()
    except Exception as error:
        print(json.dumps({'status': 'data_refresh_failed', 'reason': str(error)[:160]}))
        raise SystemExit(1)
