"""Verify durable intent ownership and discover native bracket children.

Read-only broker operations. Private cache never grants ownership without the
matching durable intent row and broker identity. No orders are placed/canceled.
"""
import json
from pathlib import Path
import sqlite3
from contextlib import closing
from decimal import Decimal
from allocated_risk import save, RiskHeld

MAX_PARENTS = 500
MAX_FETCH = 10


def field(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def identifier(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or value != value.strip():
        raise RiskHeld('Invalid owned-order identifier')
    return value


def inventory(api, root, *, fresh_order_ids=frozenset()):
    root = Path(root)
    db, cache_path = root / 'order_intents.sqlite3', root / 'pilot_owned_orders.json'
    cache = {}
    if cache_path.exists():
        if cache_path.is_symlink() or cache_path.stat().st_size > 300000:
            raise RiskHeld('Owned-order cache invalid')
        cache = json.loads(cache_path.read_text(encoding='utf-8'))
        if not isinstance(cache, dict):
            raise RiskHeld('Owned-order cache invalid')
    if not db.exists():
        if cache or fresh_order_ids:
            raise RiskHeld('Durable order ledger disappeared')
        return {'parents': [], 'allowed_order_ids': frozenset()}
    if db.is_symlink():
        raise RiskHeld('Durable order ledger cannot be a symbolic link')
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute('SELECT client_order_id,broker_order_id,symbol,side,request_json,released FROM order_intents LIMIT ?', (MAX_PARENTS+1,))]
    if len(rows) > MAX_PARENTS or set(cache) - {row['client_order_id'] for row in rows}:
        raise RiskHeld('Owned-order history exceeds bounds or was truncated')
    if not isinstance(fresh_order_ids, (set, frozenset)) or len(fresh_order_ids) > 100:
        raise RiskHeld('Fresh ownership verification limit exceeded')
    allowed, fresh, parents, fetched = set(), set(), [], 0
    for row in rows:
        client = identifier(row['client_order_id'])
        if not client.startswith(('ps1-tc-', 'ps1-tp-', 'ps1-base-', 'paper-')) or row['released'] not in (0, 1):
            raise RiskHeld('Unrecognized durable intent')
        if row['broker_order_id'] is None:
            continue  # The separate intent reconciler retains the global hold.
        broker_id = identifier(row['broker_order_id'])
        record = cache.get(client)
        request = json.loads(row['request_json'])
        if not isinstance(request, dict):
            raise RiskHeld('Invalid economic intent')
        if record is not None:
            if (not isinstance(record, dict) or record.get('broker_order_id') != broker_id
                    or record.get('symbol') != row['symbol'] or record.get('side') != row['side']
                    or not isinstance(record.get('child_ids'), list)):
                raise RiskHeld('Cached order identity does not match durable intent')
        force = broker_id in fresh_order_ids or (record is not None and bool(set(record['child_ids']) & fresh_order_ids))
        if not row['released'] or record is None or force:
            fetched += 1
            if fetched > MAX_FETCH:
                raise RiskHeld('Too many active or uncached parents; entries held')
            order = api.get_order(broker_id, nested=True)
            if any(field(order, key) != value for key, value in
                   (('id', broker_id), ('client_order_id', client), ('symbol', row['symbol']), ('side', row['side']))):
                raise RiskHeld('Broker order identity mismatch')
            children = field(order, 'legs') or []
            if not isinstance(children, (list, tuple)) or len(children) > 2:
                raise RiskHeld('Unexpected bracket children')
            if request.get('order_class') == 'bracket':
                if field(order, 'order_class') != 'bracket' or row['side'] != 'buy':
                    raise RiskHeld('Native protection was lost')
                requested, broker_qty = Decimal(str(request.get('qty'))), Decimal(str(field(order, 'qty')))
                if not requested.is_finite() or requested <= 0 or broker_qty != requested:
                    raise RiskHeld('Broker bracket quantity mismatch')
            elif children:
                raise RiskHeld('Unexpected children on non-bracket intent')
            child_ids = []
            for child in children:
                cid = identifier(field(child, 'id'))
                if (cid == broker_id or cid in child_ids or field(child, 'side') != 'sell'
                        or field(child, 'symbol') != row['symbol'] or field(child, 'type') not in ('stop', 'stop_limit', 'limit')):
                    raise RiskHeld('Invalid native protective child')
                if request.get('order_class') == 'bracket':
                    if field(child,'type') in ('stop','stop_limit'):
                        expected=Decimal(str(request['stop_loss']['stop_price']))
                        actual=Decimal(str(field(child,'stop_price')))
                    else:
                        expected=Decimal(str(request['take_profit']['limit_price']))
                        actual=Decimal(str(field(child,'limit_price')))
                    if not expected.is_finite() or actual!=expected:
                        raise RiskHeld('Broker protective price differs from reserved intent')
                child_ids.append(cid)
            if record is not None and not set(record['child_ids']).issubset(child_ids):
                raise RiskHeld('Native child identities disappeared or changed')
            record = dict(broker_order_id=broker_id, symbol=row['symbol'], side=row['side'], child_ids=child_ids)
            cache[client] = record
            fresh.update([broker_id, *child_ids])
        allowed.add(broker_id)
        for cid in record['child_ids']:
            allowed.add(identifier(cid))
        if request.get('order_class') == 'bracket':
            parents.append({'client_order_id': client, 'broker_order_id': broker_id, 'symbol': row['symbol']})
    save(cache_path, cache)
    if not fresh_order_ids.issubset(fresh):
        raise RiskHeld('New execution order ownership was not confirmed by broker')
    return {'parents': parents, 'allowed_order_ids': frozenset(allowed), 'freshly_verified_ids': frozenset(fresh)}
