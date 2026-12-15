"""Durable paper control queue, consumed by the bot's single execution loop."""
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from decimal import Decimal
from pathlib import Path

VERSION = 'paper-command-executor-v1'
PAPER = 'https://paper-api.alpaca.markets'
ACTIONS = ('pause', 'resume', 'cancel', 'cancel_all', 'close', 'close_all')


def field(value, name, default=None):
    return value.get(name, default) if isinstance(value, dict) else getattr(value, name, default)


class Queue:
    def __init__(self, path):
        self.path = str(path)
        self.storage_failed = False
        self.owned_cache = set()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as database, database:
            database.execute('CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, paused INTEGER, heartbeat REAL, version TEXT)')
            database.execute('INSERT OR IGNORE INTO state VALUES (1,0,0,?)', (VERSION,))
            database.execute('CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, owner TEXT, action TEXT, status TEXT, created REAL, updated REAL, payload TEXT)')
            database.execute('CREATE TABLE IF NOT EXISTS previews (token TEXT PRIMARY KEY, owner TEXT, expires REAL, payload TEXT, command_id TEXT)')
        self.owned_symbols()

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def state(self):
        try:
            with closing(self.connect()) as database:
                row = database.execute('SELECT paused,heartbeat,version FROM state WHERE id=1').fetchone()
                commands = database.execute('SELECT id,action,status,created,updated,payload FROM commands ORDER BY created DESC LIMIT 30').fetchall()
        except sqlite3.Error:
            self.storage_failed = True
            return {'paused': True, 'heartbeat': None, 'version': VERSION, 'online': False, 'commands': [], 'error': 'Control storage unavailable'}
        return {'paused': bool(row[0]), 'heartbeat': row[1] or None, 'version': row[2],
                'online': 0 <= time.time() - row[1] < 30,
                'commands': [dict(zip(('id', 'action', 'status', 'created', 'updated'), item[:5]),
                                  detail=json.loads(item[5]).get('detail', ''),
                                  targets=json.loads(item[5]).get('targets', [])) for item in commands]}

    def preview(self, owner, action, snapshot, targets):
        if action not in ACTIONS or not self.state()['online']:
            raise ValueError('Paper executor unavailable or unsupported action')
        if snapshot.get('endpoint') != PAPER or not snapshot.get('account_id'):
            raise ValueError('Paper account identity unavailable')
        if action.startswith('close') and snapshot.get('market_open') is not True:
            raise ValueError('Position closure is available during regular market hours only')
        orders = snapshot['orders']
        positions = snapshot['positions']
        if action == 'cancel_all':
            selected = [{'id': str(field(order, 'id')), 'symbol': field(order, 'symbol')} for order in orders]
        elif action == 'cancel':
            selected = [{'id': str(field(order, 'id')), 'symbol': field(order, 'symbol')} for order in orders if str(field(order, 'id')) in targets]
        elif action.startswith('close'):
            selected = [{'symbol': field(position, 'symbol'), 'qty': str(field(position, 'qty'))} for position in positions if action == 'close_all' or field(position, 'symbol') in targets]
        else:
            selected = []
        if action in ('close', 'cancel') and (not targets or len(selected) != len(set(targets))):
            raise ValueError('Targets changed or are unavailable')
        if action in ('close_all', 'cancel_all') and not selected:
            raise ValueError('No applicable positions or orders')
        payload = {'action': action, 'account_id': snapshot['account_id'], 'targets': selected,
                   'stage': 'start', 'cancellations': {}, 'submissions': {}, 'detail': '', 'pause_acknowledged': False}
        token = secrets.token_hex(24)
        with closing(self.connect()) as database, database:
            database.execute('INSERT INTO previews VALUES (?,?,?,?,NULL)', (token, owner, time.time() + 30, json.dumps(payload)))
            database.execute('DELETE FROM previews WHERE expires < ? AND command_id IS NULL', (time.time() - 3600,))
        return {'token': token, 'action': action, 'targets': selected, 'expires_in': 30,
                'notice': 'Cancelling orders does not disable automatic exits. Position closures use market orders; fill prices can differ from the displayed price. Entries remain paused after cancellations and closures.'}

    def submit(self, owner, token, confirmation):
        with closing(self.connect()) as database, database:
            database.execute('BEGIN IMMEDIATE')
            preview = database.execute('SELECT owner,expires,payload,command_id FROM previews WHERE token=?', (token,)).fetchone()
            if not preview or preview[0] != owner:
                raise ValueError('Invalid action preview')
            if preview[3]:
                return preview[3]
            if preview[1] < time.time():
                raise ValueError('Preview expired. Refresh before confirming.')
            payload = json.loads(preview[2])
            if self.owned_symbols():
                raise ValueError('A prior closure still requires broker reconciliation')
            if payload['action'] == 'close_all' and confirmation != 'CLOSE PAPER':
                raise ValueError('Type CLOSE PAPER to confirm')
            if confirmation != 'CONFIRM' and payload['action'] != 'close_all':
                raise ValueError('Confirmation required')
            if database.execute("SELECT 1 FROM commands WHERE status IN ('requested','acknowledged','executing')").fetchone():
                raise ValueError('Wait for the current paper action to finish')
            identifier = secrets.token_hex(16)
            now = time.time()
            database.execute('INSERT INTO commands VALUES (?,?,?,?,?,?,?)', (identifier, owner, payload['action'], 'requested', now, now, json.dumps(payload)))
            database.execute('UPDATE previews SET command_id=? WHERE token=?', (identifier, token))
        return identifier

    def save(self, identifier, status, payload):
        if payload['action'].startswith('close') and status in ('acknowledged', 'executing'):
            self.owned_cache.update(target['symbol'] for target in payload['targets'])
        with closing(self.connect()) as database, database:
            database.execute('UPDATE commands SET status=?,updated=?,payload=? WHERE id=?', (status, time.time(), json.dumps(payload), identifier))

    def owned_symbols(self):
        try:
            with closing(self.connect()) as database:
                rows = database.execute("SELECT status,payload FROM commands WHERE action IN ('close','close_all') AND status IN ('acknowledged','executing','failed','partially_completed')").fetchall()
        except sqlite3.Error:
            self.storage_failed = True
            return set(self.owned_cache)
        symbols = set()
        for status, raw in rows:
            payload = json.loads(raw)
            symbols.update(target['symbol'] for target in payload['targets'] if status in ('acknowledged', 'executing') or target['symbol'] in payload.get('review_hold_symbols', []))
        self.owned_cache = symbols
        return symbols

    def reconcile_reviews(self, api):
        with closing(self.connect()) as database:
            rows = database.execute("SELECT id,status,payload FROM commands WHERE status IN ('failed','partially_completed')").fetchall()
        for identifier, status, raw in rows:
            payload = json.loads(raw)
            if not payload.get('review_hold_symbols'):
                continue
            try:
                positions = {field(position, 'symbol') for position in api.list_positions()}
                holds = set()
                for symbol, submitted in payload['submissions'].items():
                    if submitted.get('state') in ('completed', 'ended'):
                        continue
                    order = api.get_order_by_client_order_id(submitted['client_id'])
                    broker_status = field(order, 'status')
                    if broker_status == 'filled' and symbol not in positions:
                        submitted['state'] = 'completed'
                    elif broker_status in ('canceled', 'expired', 'rejected'):
                        submitted['state'] = 'ended'
                    else:
                        holds.add(symbol)
                for order_id in payload['cancellations']:
                    order = api.get_order(order_id)
                    if field(order, 'status') not in ('canceled', 'expired', 'rejected', 'filled'):
                        holds.add(field(order, 'symbol'))
                payload['review_hold_symbols'] = sorted(holds)
                if not holds:
                    payload['detail'] = 'Broker state reconciled after an error. Review outcome before explicitly resuming entries.'
                self.save(identifier, status, payload)
            except Exception:
                continue

    def tick(self, api, endpoint):
        if endpoint.rstrip('/') != PAPER:
            raise ValueError('Paper executor refuses non-paper endpoint')
        self.reconcile_reviews(api)
        with closing(self.connect()) as database, database:
            if self.storage_failed:
                database.execute('UPDATE state SET paused=1 WHERE id=1')
                self.storage_failed = False
            database.execute('UPDATE state SET heartbeat=?,version=? WHERE id=1', (time.time(), VERSION))
            row = database.execute("SELECT id,action,status,payload,created FROM commands WHERE status IN ('requested','acknowledged','executing') ORDER BY created LIMIT 1").fetchone()
        if not row:
            return
        identifier, action, status, raw, created = row
        payload = json.loads(raw)
        try:
            if status == 'requested' and time.time() - created > 120:
                raise ValueError('Requested action expired before executor acknowledgement')
            account = api.get_account()
            if str(field(account, 'id')) != payload['account_id']:
                raise ValueError('Account identity changed')
            if status == 'requested':
                with closing(self.connect()) as database, database:
                    database.execute('UPDATE state SET paused=? WHERE id=1', (0 if action == 'resume' else 1,))
                payload['pause_acknowledged'] = action != 'resume'
                self.save(identifier, 'completed' if action in ('pause', 'resume') else 'acknowledged', payload)
                return
            if action.startswith('close') and field(api.get_clock(), 'is_open') is not True:
                raise ValueError('Market closed before the closure completed')
            orders = api.list_orders(status='open', limit=500)
            symbols = {target.get('symbol') for target in payload['targets']}
            selected_ids = {target.get('id') for target in payload['targets']}
            applicable = [order for order in orders if str(field(order, 'id')) in selected_ids or (action.startswith('close') and field(order, 'symbol') in symbols)]
            if payload['stage'] == 'start':
                payload['stage'] = 'cancel'
                self.save(identifier, 'executing', payload)
            for order in applicable:
                order_id = str(field(order, 'id'))
                if order_id not in payload['cancellations']:
                    payload['cancellations'][order_id] = 'intent'
                    self.save(identifier, 'executing', payload)
                    api.cancel_order(order_id)
                    payload['cancellations'][order_id] = 'requested'
                    self.save(identifier, 'executing', payload)
                    return
            if applicable:
                payload['detail'] = 'Waiting for broker cancellation confirmation'
                self.save(identifier, 'executing', payload)
                return
            if action.startswith('cancel'):
                for order_id in selected_ids:
                    state = field(api.get_order(order_id), 'status')
                    if state not in ('canceled', 'expired', 'rejected'):
                        raise ValueError('Order filled or has an unresolved cancellation; review required')
                self.save(identifier, 'completed', payload)
                return
            positions = {field(position, 'symbol'): position for position in api.list_positions()}
            for index, target in enumerate(payload['targets']):
                symbol = target['symbol']
                submitted = payload['submissions'].get(symbol)
                if submitted:
                    order = api.get_order_by_client_order_id(submitted['client_id'])
                    state = field(order, 'status')
                    if state == 'filled' and symbol not in positions:
                        submitted['state'] = 'completed'
                        continue
                    if state in ('canceled', 'expired', 'rejected'):
                        raise ValueError('Closure order ended without confirmed position closure')
                    submitted['state'] = 'partially_filled' if state == 'partially_filled' else 'pending'
                    self.save(identifier, 'executing', payload)
                    return
                if symbol not in positions or Decimal(str(field(positions[symbol], 'qty'))) != Decimal(target['qty']):
                    raise ValueError('Position quantity changed since preview')
                client_id = 'pcc-' + identifier[:22] + '-' + str(index)
                payload['submissions'][symbol] = {'client_id': client_id, 'state': 'intent'}
                self.save(identifier, 'executing', payload)
                quantity = Decimal(target['qty'])
                api.submit_order(symbol=symbol, qty=str(abs(quantity)), side='sell' if quantity > 0 else 'buy',
                                 type='market', time_in_force='day', client_order_id=client_id)
                payload['submissions'][symbol]['state'] = 'pending'
                self.save(identifier, 'executing', payload)
                return
            self.save(identifier, 'completed', payload)
        except Exception:
            payload['detail'] = 'Action needs review; entries remain paused. Broker state must be reconciled before another action.'
            completed = any(item.get('state') == 'completed' for item in payload['submissions'].values())
            if action.startswith('close'):
                payload['review_hold_symbols'] = [target['symbol'] for target in payload['targets']]
            self.save(identifier, 'partially_completed' if completed else 'failed', payload)
            with closing(self.connect()) as database, database:
                database.execute('UPDATE state SET paused=1 WHERE id=1')
