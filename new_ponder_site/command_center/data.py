import hashlib
import json
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from ..workspace_api import WorkspaceData, freshness, number
from .feed_health import SOURCE_POLICIES, aware, bot_health, source_health


class ConcurrentWorkspace(WorkspaceData):
    def collect(self, period):
        if self.archive:
            return super().collect(period)
        timeframe = '5Min' if period == '1D' else '1D'
        paths = {'account': '/v2/account', 'positions': '/v2/positions', 'clock': '/v2/clock',
                 'orders': '/v2/orders?status=all&limit=30',
                 'history': '/v2/account/portfolio/history?period=' + period + '&timeframe=' + timeframe}
        results, sources = {}, []
        with ThreadPoolExecutor(max_workers=5) as executor:
            pending = {name: executor.submit(self.broker, path) for name, path in paths.items()}
            for name, future in pending.items():
                try:
                    results[name] = future.result()
                    sources.append({'name': name, 'timestamp': datetime.now(timezone.utc).isoformat(), 'status': 'fresh'})
                except Exception:
                    sources.append({'name': name, 'timestamp': None, 'status': 'unavailable'})
        account = results.get('account') if isinstance(results.get('account'), dict) else {}
        history = results.get('history') if isinstance(results.get('history'), dict) else {}
        positions = results.get('positions') if isinstance(results.get('positions'), list) else []
        orders = results.get('orders') if isinstance(results.get('orders'), list) else []
        clock = results.get('clock') if isinstance(results.get('clock'), dict) else {}
        endpoint = os.getenv('BASE_URL') or os.getenv('APCA_API_BASE_URL', '')
        return {'mode': 'paper' if endpoint.rstrip('/') == 'https://paper-api.alpaca.markets' else 'unverified', 'connected': bool(account), 'observed_at': next((source['timestamp'] for source in sources if source['name'] == 'account'), None),
                'account': {key: number(account.get(key)) for key in ('equity', 'last_equity', 'cash', 'buying_power')},
                'positions_known': isinstance(results.get('positions'), list),
                'positions': [{key: row.get(key) for key in ('symbol', 'qty', 'market_value', 'unrealized_pl')} for row in positions],
                'orders': [{key: row.get(key) for key in ('symbol', 'side', 'status', 'filled_at', 'submitted_at', 'filled_qty', 'filled_avg_price')} for row in orders],
                'history': [{'date': datetime.fromtimestamp(stamp, timezone.utc).isoformat(), 'equity': number(value)} for stamp, value in zip(history.get('timestamp', []), history.get('equity', []))],
                'history_note': 'Broker account valuations in USD. Changes may include cash flows; missing observations remain gaps.',
                'sources': sources, 'market_open': clock.get('is_open'), 'period': period}


def clean(value):
    text = str(value)[:600]
    return re.sub(r'(?i)(password|secret|api[_-]?key|bearer|token)\s*[=:]\s*\S+', r'\1=[redacted]', text)


def read_record(path):
    try:
        if path.stat().st_size > 8000000:
            return {}
        result = json.loads(path.read_text(encoding='utf-8-sig'))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


class CollectionBusy(RuntimeError):
    pass


class Data:
    def __init__(self, root, archive=None, worker_view=None, sensor_view=None):
        self.root = Path(root)
        self.workspace = ConcurrentWorkspace(root, archive)
        self.worker_view = worker_view or (lambda: {'online': False, 'telemetry': {}})
        self.sensor_view = sensor_view or (lambda: {'online': False, 'sample': None})
        self.last = {}
        self.cache = {}
        self.locks = {True: threading.Lock(), False: threading.Lock()}

    def sources(self):
        result = []
        for label, filename, kind, maximum_age, cadence in SOURCE_POLICIES:
            record = read_record(self.root / 'static/research' / filename)
            result.append({'name': label, 'file': filename, 'available': bool(record),
                           'cadence': cadence, **source_health(record, kind, maximum_age)})
        return result

    def services(self):
        result = []
        for unit in ('tradebot.service', 'tradebot-dashboard.service'):
            try:
                process = subprocess.run(['systemctl', 'show', unit, '--property=ActiveState', '--property=ExecMainStartTimestamp', '--property=NRestarts'],
                                         capture_output=True, text=True, timeout=2)
                fields = dict(line.split('=', 1) for line in process.stdout.splitlines() if '=' in line)
                if process.returncode or not fields:
                    raise ValueError('Service status unavailable')
                current = {'name': unit, 'state': fields.get('ActiveState', 'unknown'),
                           'started_at': fields.get('ExecMainStartTimestamp'), 'restart_count': fields.get('NRestarts'),
                           'collected_at': datetime.now(timezone.utc).isoformat(), 'error': None}
                self.last[unit] = current
            except (OSError, ValueError, subprocess.TimeoutExpired):
                current = dict(self.last.get(unit, {'name': unit, 'state': 'unknown', 'collected_at': None}), error='Current collection unavailable')
            result.append(current)
        return result

    def notifications(self):
        record = read_record(self.root / 'static/research/notifications_latest.json')
        valid = isinstance(record.get('alerts'), list)
        error = None
        if valid:
            self.last['notifications'] = record
        else:
            record = self.last.get('notifications', {})
            error = 'Current notification feed unavailable; retained alerts are last known.'
        try:
            observed = aware(record.get('updated_at'), assume_utc=True).isoformat()
        except (ValueError, TypeError, OverflowError):
            observed = None
        health = source_health({'updated_at': observed} if observed else {}, 'intraday', 900)
        items, seen = [], set()
        for row in record.get('alerts', [])[:100]:
            if not isinstance(row, dict):
                continue
            title = re.sub(r'https?://\S+', '[link omitted]', clean(row.get('title') or 'Alert'))
            message = re.sub(r'https?://\S+', '[link omitted]', clean(row.get('message') or 'No detail provided'))
            level = row.get('level') if row.get('level') in ('critical', 'warning', 'info') else 'info'
            identifier = hashlib.sha256((title + '\0' + message + '\0' + level).encode()).hexdigest()[:20]
            if identifier not in seen:
                items.append({'id': identifier, 'title': title, 'message': message, 'level': level})
                seen.add(identifier)
        delivery = read_record(self.root / 'push_delivery_status.json')
        delivery_status = delivery.get('status')
        if delivery_status not in ('server_accepted', 'rejected', 'unconfirmed', 'not_configured'):
            delivery_status = 'not_observed'
        try:
            attempted = aware(delivery.get('attempted_at')).isoformat()
        except (ValueError, TypeError, OverflowError):
            attempted = None
        code = delivery.get('http_status')
        return {'items': items, 'observed_at': observed, 'collected_at': datetime.now(timezone.utc).isoformat(),
                'status': health['status'] if valid else 'unavailable', 'error': error,
                'delivery': {'channel': 'ntfy', 'status': delivery_status, 'attempted_at': attempted,
                             'http_status': code if type(code) is int and 100 <= code <= 599 else None,
                             'device_receipt': 'unconfirmed'}}

    def collect(self, period='1M', include_broker=True):
        key = (period, include_broker)
        lock = self.locks[include_broker]
        if not lock.acquire(blocking=False):
            raise CollectionBusy('A collection is already in progress')
        try:
            cached = self.cache.get(key)
            if cached and time.monotonic() - cached[0] < 15:
                return cached[1]
            now = datetime.now(timezone.utc).isoformat()
            workspace = (self.workspace.snapshot(period) if include_broker else
                         {'mode':'not_requested','connected':False,'collection_skipped':True,'account':{},
                          'positions_known':False,'positions':[],'orders':[],'sources':[],'observed_at':None,'history':[],
                          'error':'Open the Paper account to request current broker data.'})
            if workspace.get('connected'):
                self.last['workspace'] = workspace
            elif include_broker and self.last.get('workspace'):
                previous = self.last['workspace']
                workspace = dict(previous, connected=False, sources=workspace.get('sources', []),
                                 error='Current broker collection unavailable; account values are last known')
            orders = []
            orders_error = None
            try:
                if not include_broker:raise ValueError('Broker data not requested on this page')
                orders = self.workspace.broker('/v2/orders?status=open&limit=500')
                if not isinstance(orders, list):
                    raise ValueError('Invalid orders')
                orders = [{key: record.get(key) for key in ('id', 'symbol', 'side', 'status', 'qty', 'filled_qty', 'submitted_at', 'client_order_id')} for record in orders]
                self.last['open_orders'] = {'items': orders, 'observed_at': now}
            except Exception:
                orders_error = 'Current open orders unavailable'
                orders = self.last.get('open_orders', {}).get('items', []) if include_broker else []
            worker = self.worker_view()
            monitor = self.sensor_view()
            sources = self.sources()
            notes = read_record(self.root / 'static/research/learning_lab_latest.json')
            validation = read_record(self.root / 'static/research/paper_switch_validation_latest.json')
            historical = validation.get('historical_baseline') if isinstance(validation.get('historical_baseline'), dict) else {}
            market = read_record(self.root / 'static/research/market_intelligence_latest.json')
            regime = read_record(self.root / 'static/research/market_regime_filter_latest.json')
            try:
                regime_observed = aware(regime.get('updated_at'), assume_utc=True).isoformat()
            except (TypeError, ValueError, OverflowError):
                regime_observed = None
            bot = bot_health(read_record(self.root / 'bot_status.json'))
            bot['reason'] = clean(bot['reason'])
            market_summary = market.get('summary') if isinstance(market.get('summary'), dict) else {}
            selector = read_record(self.root / 'paper_switch_data/latest.json')
            observed = selector.get('context', {}).get('now')
            decision = selector.get('decision', {})
            studies = []
            for row in worker.get('telemetry', {}).get('jobs', [])[:30]:
                if isinstance(row, dict):
                    metrics = row.get('metrics') if isinstance(row.get('metrics'), dict) else {}
                    studies.append({'symbol': clean(row.get('symbol', 'Unknown')), 'kind': clean(row.get('kind', 'Unknown')),
                                    'status': clean(row.get('status', 'Unknown')), 'net_pnl': metrics.get('net_pnl'),
                                    'closed_trades': metrics.get('closed_trades')})
            result = {'schema_version': 1, 'collected_at': now, 'workspace': workspace,
                      'performance': {key: historical.get(key) for key in ('closed_trades', 'gross_realized_pnl', 'recorded_fees_signed', 'net_realized_pnl', 'cash_reconciliation_difference', 'first_fill', 'last_fill')},
                      'open_orders': {'items': orders, 'observed_at': self.last.get('open_orders', {}).get('observed_at'), 'error': orders_error},
                      'worker': worker, 'monitor': monitor, 'services': self.services(), 'research_sources': sources, 'bot': bot,
                      'notifications': self.notifications(),
                      'research': {'studies': studies, 'review_count': worker.get('telemetry', {}).get('queue', {}).get('review_required'),
                                   'notes': [{'recorded_at': row.get('recorded_at'), 'category': clean(row.get('category', 'Review')),
                                              'evidence': clean(row.get('evidence', ''))} for row in notes.get('notes', [])[-30:] if isinstance(row, dict)]},
                      'market': {'condition': clean(regime.get('regime') or market.get('market_trend') or market.get('regime') or market_summary.get('market_regime', 'Unknown')),
                                 'observed_at': regime_observed or market.get('updated_at') or market.get('generated_at'),
                                 'scope': 'Research regime; distinct from the bot SPY trend gate'},
                      'decision': {'selected': clean(decision.get('selected', 'Unknown')), 'reason': clean(decision.get('reason', 'Unavailable')),
                                   'symbols': decision.get('allowed_symbols', []) if freshness(observed) == 'fresh' and bot['freshness'] == 'fresh' and bot['state'] == 'scanning' else [],
                                   'historical_symbols': decision.get('allowed_symbols', []), 'observed_at': observed, 'freshness': freshness(observed)},
                      'versions': {name: self.file_hash(name) for name in ('bot.py', 'paper_setup_router.py', 'new_ponder_site/command_center/routes.py')}}
            self.cache[key] = (time.monotonic(), result)
            return result
        finally:
            lock.release()

    def file_hash(self, name):
        try:
            return hashlib.sha256((self.root / name).read_bytes()).hexdigest()
        except OSError:
            return None

    def action_snapshot(self):
        account = self.workspace.broker('/v2/account')
        clock = self.workspace.broker('/v2/clock')
        return {'endpoint': 'https://paper-api.alpaca.markets', 'account_id': str(account['id']), 'market_open': clock['is_open'],
                'orders': self.workspace.broker('/v2/orders?status=open&limit=500'),
                'positions': self.workspace.broker('/v2/positions')}

    def context(self, controls, include_processes=False):
        current = self.collect()
        workspace = current['workspace']
        monitor = current['monitor']
        sample = monitor.get('sample')
        hardware = None
        if sample:
            hardware = {key: sample.get(key) for key in ('sampled_at', 'hardware', 'gpus', 'gpu_job', 'errors')}
            if include_processes:
                hardware['processes'] = sample.get('processes', [])
        return {'schema_version': 1, 'collected_at': current['collected_at'], 'account_mode': workspace.get('mode', 'unknown'),
                'broker_connected': workspace.get('connected'), 'account_observed_at': workspace.get('observed_at'),
                'account': workspace.get('account'), 'positions_known': workspace.get('positions_known'),
                'positions': workspace.get('positions'), 'recent_orders': workspace.get('orders'),
                'open_orders': current['open_orders'], 'services': current['services'],
                'sources': workspace.get('sources', []) + current['research_sources'], 'deployed_sha256': current['versions'],
                'decision': current['decision'], 'bot': current['bot'], 'research': current['research'],
                'notifications': current['notifications'],
                'research_worker': {'online': current['worker'].get('online'), 'seen': current['worker'].get('seen'),
                                    'state': current['worker'].get('telemetry', {}).get('state')},
                'hardware_monitor': {'online': monitor.get('online'), 'seen': monitor.get('seen'), 'sample': hardware},
                'paper_controls': controls, 'limitations': ['Cash balances and equity changes are not reconciled trading returns.',
                    'Research outcomes do not independently establish an execution edge.', 'File hashes do not prove the loaded bot code.']}
