"""Read-only paper account presentation. No order submission capability."""
import csv
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from flask import Blueprint, jsonify, request, session


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def freshness(value):
    try:
        normalized = re.sub(r'(\.\d{6})\d+', r'\1', str(value).replace('Z', '+00:00'))
        stamp = datetime.fromisoformat(normalized)
        if stamp.tzinfo is None:
            return 'unknown timezone'
        age = (datetime.now(timezone.utc) - stamp).total_seconds()
        return 'fresh' if -30 <= age <= 120 else 'stale'
    except (ValueError, TypeError):
        return 'unavailable'


def read_json(path):
    try:
        result = json.loads(Path(path).read_text(encoding='utf-8'))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class WorkspaceData:
    def __init__(self, root, archive=None):
        self.root = Path(root)
        self.archive = Path(archive) if archive else None
        self.cache = {}
        self.lock = threading.Lock()

    def broker(self, path):
        endpoint = os.getenv('BASE_URL') or os.getenv('APCA_API_BASE_URL', '')
        if endpoint.rstrip('/') != 'https://paper-api.alpaca.markets':
            raise ValueError('Paper endpoint not configured')
        key, secret = os.getenv('APCA_API_KEY_ID'), os.getenv('APCA_API_SECRET_KEY')
        if not key or not secret:
            raise ValueError('Credentials unavailable')
        req = Request(endpoint.rstrip('/') + path, method='GET', headers={
            'APCA-API-KEY-ID': key, 'APCA-API-SECRET-KEY': secret})
        with build_opener(NoRedirect()).open(req, timeout=3) as response:
            return json.load(response)

    def snapshot(self, period):
        with self.lock:
            cached = self.cache.get(period)
            if cached and time.monotonic() - cached[0] < 15:
                return cached[1]
            result = self.collect(period)
            self.cache[period] = (time.monotonic(), result)
            return result

    def collect(self, period):
        result = {'mode': 'archive' if self.archive else 'paper', 'account': {},
                  'positions': [], 'orders': [], 'history': [], 'sources': [],
                  'observed_at': None, 'connected': False, 'period': period}
        if self.archive:
            source = read_json(self.archive / 'paper-switching/verified-monitor-snapshot.json')
            result['observed_at'] = source.get('observed_at')
            result['history_note'] = 'Archived daily closing snapshots. Original timestamps have no timezone; gaps are preserved.'
            daily = {}
            try:
                with (self.archive / 'server-equity-2026-10-15.csv').open() as handle:
                    for row in csv.DictReader(handle):
                        daily[row['timestamp'][:10]] = number(row.get('portfolio_value'))
                result['history'] = [{'date': date, 'equity': value} for date, value in sorted(daily.items()) if value is not None]
            except OSError:
                pass
            switching = source.get('paper_switching', {})
        else:
            source = {}
            for name, path in [('account', '/v2/account'), ('positions', '/v2/positions'),
                               ('clock', '/v2/clock'), ('recent_orders', '/v2/orders?status=all&limit=30')]:
                try:
                    source[name] = self.broker(path)
                    observed = datetime.now(timezone.utc).isoformat()
                    result['sources'].append({'name': name, 'timestamp': observed, 'status': 'fresh'})
                    if name == 'account':
                        result['connected'] = True
                        result['observed_at'] = observed
                except Exception:
                    result['sources'].append({'name': name, 'timestamp': None, 'status': 'unavailable'})
            try:
                timeframe = '5Min' if period == '1D' else '1D'
                history = self.broker('/v2/account/portfolio/history?period=' + period + '&timeframe=' + timeframe)
                result['history'] = [{'date': datetime.fromtimestamp(stamp, timezone.utc).isoformat(), 'equity': number(value)}
                                     for stamp, value in zip(history.get('timestamp', []), history.get('equity', []))]
            except Exception:
                pass
            result['history_note'] = 'Broker equity valuations; changes may include cash flows. Not reconciled trading returns.'
            switching = read_json(self.root / 'paper_switch_data/latest.json')
        account = source.get('account', {})
        result['account'] = {key: number(account.get(key)) for key in ('equity', 'last_equity', 'cash', 'buying_power')}
        result['market_open'] = source.get('clock', {}).get('is_open')
        result['positions_known'] = isinstance(source.get('positions'), list)
        for position in source.get('positions', []):
            result['positions'].append({key: position.get(key) for key in ('symbol', 'qty', 'market_value', 'unrealized_pl')})
        for order in source.get('recent_orders', [])[:12]:
            result['orders'].append({key: order.get(key) for key in ('symbol', 'side', 'status', 'filled_at', 'submitted_at', 'filled_qty', 'filled_avg_price')})
        decision = switching.get('decision', {})
        result['switching'] = {key: decision.get(key) for key in ('selected', 'reason', 'allowed_symbols')}
        switch_time = switching.get('observed_at') or switching.get('context', {}).get('now')
        result['sources'].append({'name': 'Paper selector', 'timestamp': switch_time, 'status': freshness(switch_time)})
        if self.archive:
            result['sources'].append({'name': 'Broker archive', 'timestamp': result['observed_at'], 'status': 'archived'})
        for label, filename in [('Market research', 'market_intelligence_latest.json'), ('Setup research', 'setup_performance_latest.json'), ('Forward simulations', 'forward_setup_simulations_latest.json')]:
            feed = read_json(self.root / 'static/research' / filename)
            stamp = feed.get('generated_at') or feed.get('updated_at') or feed.get('timestamp')
            result['sources'].append({'name': label, 'timestamp': stamp, 'status': freshness(stamp)})
        return result


def create_workspace_blueprint(root, archive=None):
    blueprint = Blueprint('workspace', __name__)
    provider = WorkspaceData(root, archive)

    @blueprint.get('/api/workspace')
    def workspace():
        if not session.get('authenticated'):
            return jsonify(error='Authentication required'), 401
        period = request.args.get('period', '1M')
        if period not in ('1D', '1W', '1M', '1A'):
            return jsonify(error='Invalid period'), 400
        response = jsonify(provider.snapshot(period))
        response.headers['Cache-Control'] = 'no-store'
        return response

    return blueprint
