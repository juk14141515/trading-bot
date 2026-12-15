"""Dedicated-account allocation NAV from broker equity, not submission logs.

Bootstrap requires an eligible flat account, no orders, stable equity/cash and
complete activity pagination. Fixed allocation500 never expands with deposits.
All subsequent non-bootstrap fills must belong to explicit verified order IDs.
Cash movements are subtracted from equity change; fees remain in broker equity.
Unknown corporate actions/journals, shorts, incomplete pages and foreign fills
hold entries rather than guessing. No order writes or secret access.

Broker totals include actual charged fees; per-trade net fees remain separately
unverified. No account data is written to a public/static directory.
"""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import time

from allocated_risk import initialize, observe, number, instant, save, RiskHeld, periods, LIMITS
from process_lock import acquire

MAX_EVENTS = 2000
MAX_PAGES = 20
PAGE_SIZE = 100


def fingerprint(event):
    names = ('id','activity_type','type','order_id','symbol','side','qty','price','transaction_time','date','net_amount')
    data = {key: None if field(event, key) is None else str(field(event, key)) for key in names}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def history_digest(mapping):
    if not isinstance(mapping, dict) or len(mapping) > MAX_EVENTS:
        raise RiskHeld('Invalid activity integrity mapping')
    for key, value in mapping.items():
        text(key, 'activity integrity ID')
        if not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdef' for c in value):
            raise RiskHeld('Invalid activity integrity fingerprint')
    return hashlib.sha256(json.dumps(mapping,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def verified_integrity(root, risk_state=None):
    path = Path(root)/'pilot_activity_integrity.json'
    try:
        if path.is_symlink() or path.stat().st_size > 1000000:
            raise ValueError()
        mapping = json.loads(path.read_text(encoding='utf-8'))
        if risk_state is None:
            rp=Path(root)/'allocated_risk_state.json'
            if rp.is_symlink() or rp.stat().st_size > 8192:
                raise ValueError()
            risk_state=json.loads(rp.read_text(encoding='utf-8'))
        if history_digest(mapping) != risk_state['activity_history_digest']:
            raise ValueError()
        return mapping
    except (OSError,ValueError,KeyError,TypeError):
        raise RiskHeld('Activity integrity/risk cross-reference is missing or inconsistent') from None


def field(item, name, default=None):
    return item.get(name, default) if isinstance(item, dict) else getattr(item, name, default)


def text(value, label):
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or not value.isascii() or value != value.strip():
        raise RiskHeld('Invalid ' + label)
    return value


def activities(api):
    """Fully paginated bounded history; duplicates or ambiguity block entries."""
    result, token, tokens, ids = [], None, set(), set()
    started = time.monotonic()
    for _ in range(MAX_PAGES):
        if time.monotonic() - started > 15:
            raise RiskHeld('Activity reconciliation exceeded time budget')
        args = dict(direction='asc', page_size=PAGE_SIZE)
        if token:
            args['page_token'] = token
        rows = api.get_activities(**args)
        if not isinstance(rows, (list, tuple)) or len(rows) > PAGE_SIZE:
            raise RiskHeld('Invalid activity page')
        for row in rows:
            identifier = text(field(row, 'id'), 'activity ID')
            if identifier in ids:
                raise RiskHeld('Duplicate or unstable activity pagination')
            ids.add(identifier)
            result.append(row)
        if len(rows) < PAGE_SIZE:
            return result
        token = field(rows[-1], 'id')
        if token in tokens:
            raise RiskHeld('Repeated activity page')
        tokens.add(token)
    raise RiskHeld('Activity history reached bounded limit; archive review required')


def account_values(account):
    if (str(field(account, 'status')) != 'ACTIVE' or field(account, 'trading_blocked') is not False
            or field(account, 'account_blocked') is not False or field(account, 'currency') != 'USD'):
        raise RiskHeld('Account eligibility/currency is unverified')
    identifier = text(str(field(account, 'id', '')), 'account identity')
    equity, cash = number(str(field(account, 'equity')), True), number(str(field(account, 'cash')))
    if cash < 0:
        raise RiskHeld('Negative account cash or margin borrowing')
    return hashlib.sha256(identifier.encode()).hexdigest(), equity, cash


def capture(api, now=None):
    started = time.monotonic()
    first = account_values(api.get_account())
    positions = api.list_positions()
    orders = api.list_orders(status='open', limit=500)
    if not isinstance(positions, (list, tuple)) or not isinstance(orders, (list, tuple)) or len(orders) >= 500:
        raise RiskHeld('Position/order snapshots incomplete')
    events = activities(api)
    second = account_values(api.get_account())
    clock = api.get_clock()
    current = datetime.now(timezone.utc) if now is None else instant(now)
    stamp = str(field(clock, 'timestamp'))
    t = instant(stamp)
    if first[0] != second[0] or first[2] != second[2] or (not positions and first[1] != second[1]) or time.monotonic() - started > 20 or not -2 <= (current-t).total_seconds() <= 30:
        raise RiskHeld('Account changed or snapshot became stale during reconciliation')
    values, total = {}, Decimal(0)
    for p in positions:
        symbol = text(field(p, 'symbol'), 'position symbol')
        if symbol in values:
            raise RiskHeld('Duplicate position')
        q, v = number(str(field(p, 'qty')), True), number(str(field(p, 'market_value')), True)
        values[symbol] = q
        total += v
    if abs(second[2] + total - second[1]) > Decimal('.05'):
        raise RiskHeld('Cash and position marks do not reconcile to broker equity')
    return dict(account_hash=second[0], equity=second[1], cash=second[2], positions=values,
                orders=orders, events=events, timestamp=t.isoformat(), now=current.isoformat())


def read_baseline(path):
    try:
        if path.is_symlink() or path.stat().st_size > 1000000:
            raise ValueError()
        b = json.loads(path.read_text(encoding='utf-8'))
        if b['schema'] != 1 or number(b['allocation'], True) != 500:
            raise ValueError()
        number(b['opening_equity'], True)
        number(b['opening_cash'])
        instant(b['opened_at'])
        if not isinstance(b['activity_ids'], list) or len(b['activity_ids']) > MAX_EVENTS or len(set(b['activity_ids'])) != len(b['activity_ids']):
            raise ValueError()
        for item in b['activity_ids']:
            text(item, 'baseline activity ID')
        if not isinstance(b['activity_fingerprints'], dict) or set(b['activity_fingerprints']) != set(b['activity_ids']):
            raise ValueError()
        text(b['account_hash'], 'baseline account fingerprint')
        return b
    except (OSError, ValueError, KeyError, TypeError):
        raise RiskHeld('Allocation baseline missing or invalid; explicit flat bootstrap required') from None


def bootstrap(api, root, *, paper_mode_verified=False, now=None):
    if paper_mode_verified is not True:
        raise RiskHeld('Automatic live bootstrap is forbidden')
    root = Path(root)
    baseline, risk_path = root / 'allocation_baseline.json', root / 'allocated_risk_state.json'
    with acquire(root / '.allocation-accounting.lock'):
        if os.path.lexists(baseline) or os.path.lexists(risk_path):
            raise RiskHeld('Existing allocation/risk state is never reset')
        snap = capture(api, now)
        if snap['positions'] or snap['orders'] or min(snap['equity'], snap['cash']) < 500:
            raise RiskHeld('Bootstrap requires flat funded account with at least500 cash')
        b = dict(schema=1, allocation='500', opening_equity=str(snap['equity']),
                 opening_cash=str(snap['cash']),
                 account_hash=snap['account_hash'], opened_at=snap['timestamp'],
                 activity_ids=[field(row, 'id') for row in snap['events']],
                 activity_fingerprints={field(row,'id'):fingerprint(row) for row in snap['events']})
        # Crash between these two writes leaves an incomplete bootstrap, which
        # blocks entries and requires explicit review rather than reseeding risk.
        save(baseline, b)
        save(root/'pilot_activity_integrity.json',b['activity_fingerprints'])
        initialize(risk_path, '500', snap['timestamp'], verified_flat_opening=True,
                   evidence_digest=history_digest(b['activity_fingerprints']))
        return {'initialized': True, 'allocation': '500', 'trading_enabled': False}


def refresh(api, root, *, allowed_order_ids, now=None, ownership_verifier=None):
    root = Path(root)
    with acquire(root / '.allocation-accounting.lock'):
        baseline = read_baseline(root / 'allocation_baseline.json')
        snap = capture(api, now)
        if snap['account_hash'] != baseline['account_hash']:
            raise RiskHeld('Account identity changed after bootstrap')
        if not isinstance(allowed_order_ids, (set, frozenset)) or len(allowed_order_ids) > MAX_EVENTS:
            raise RiskHeld('Verified order-ownership inventory required')
        for identifier in allowed_order_ids:
            text(identifier, 'owned order ID')
        seen_ids = {field(row, 'id') for row in snap['events']}
        if not set(baseline['activity_ids']).issubset(seen_ids):
            raise RiskHeld('Broker history changed or opening events disappeared')
        known = set(baseline['activity_ids'])
        integrity_path = root / 'pilot_activity_integrity.json'
        previous = verified_integrity(root)
        digests = {field(row,'id'):fingerprint(row) for row in snap['events']}
        if any(digests.get(key) != value for key, value in previous.items()) or any(digests.get(key) != value for key, value in baseline['activity_fingerprints'].items()):
            raise RiskHeld('Previously observed broker activity disappeared or changed')
        new_fill_orders = frozenset(field(row,'order_id') for row in snap['events'] if field(row,'id') not in previous and field(row,'activity_type') == 'FILL')
        if new_fill_orders:
            if ownership_verifier is None:
                from owned_pilot_orders import inventory
                confirmed = inventory(api, root, fresh_order_ids=new_fill_orders)['freshly_verified_ids']
            else:
                confirmed = ownership_verifier(new_fill_orders)
            if not new_fill_orders.issubset(confirmed):
                raise RiskHeld('New execution ownership is unverified')
            allowed_order_ids=frozenset(allowed_order_ids) | frozenset(confirmed)
        outside_flows, expected_cash, quantities, executions = Decimal(0), Decimal(baseline['opening_cash']), {}, []
        for event in snap['events']:
            if field(event, 'id') in known:
                continue
            kind = field(event, 'activity_type')
            if kind == 'FILL':
                if field(event, 'order_id') not in allowed_order_ids or field(event, 'type') not in ('fill', 'partial_fill'):
                    raise RiskHeld('Foreign or unknown execution requires review')
                t = instant(str(field(event, 'transaction_time')))
                if t < instant(baseline['opened_at']) or t > instant(snap['timestamp']):
                    raise RiskHeld('Execution chronology is unverified')
                symbol = text(field(event, 'symbol'), 'fill symbol')
                q = number(str(field(event, 'qty')), True)
                price = number(str(field(event, 'price')), True)
                side = field(event, 'side')
                if side not in ('buy', 'sell'):
                    raise RiskHeld('Unknown execution side')
                expected_cash += -q*price if side == 'buy' else q*price
                quantities[symbol] = quantities.get(symbol, Decimal(0)) + (q if side == 'buy' else -q)
                if quantities[symbol] < 0:
                    raise RiskHeld('Missing opening inventory or unexpected short execution')
                executions.append({key: field(event, key) for key in ('id', 'order_id', 'symbol', 'side', 'qty', 'price', 'transaction_time', 'type')})
            elif kind in ('CSD', 'CSR', 'INT'):
                from zoneinfo import ZoneInfo
                opened_day = instant(baseline['opened_at']).astimezone(ZoneInfo('America/New_York')).date().isoformat()
                event_day = field(event, 'date')
                if not isinstance(event_day, str) or event_day < opened_day or event_day > instant(snap['timestamp']).astimezone(ZoneInfo('America/New_York')).date().isoformat():
                    raise RiskHeld('Cash-flow date is missing or predates the opening baseline')
                amount = number(str(field(event, 'net_amount')))
                if (kind == 'CSD' and amount <= 0) or (kind == 'CSR' and amount >= 0):
                    raise RiskHeld('Cash-flow sign is inconsistent')
                # Funding stays unallocated; interest on unallocated cash is not
                # strategy performance. Neither can dilute or reset a loss halt.
                outside_flows += amount if kind != 'INT' else max(Decimal(0),amount)
                expected_cash += amount
            elif kind in ('FEE', 'CFEE', 'TAF', 'SEC', 'COMM', 'DIV', 'DIVNRA'):
                amount = number(str(field(event, 'net_amount')))
                expected_cash += amount
                if kind in ('DIV','DIVNRA'):
                    # Entitlement to delayed/pre-bootstrap dividends is not
                    # proven. Exclude positive credits; retain negative charges
                    # conservatively rather than letting income mask losses.
                    outside_flows += max(Decimal(0),amount)
                # These charges/income are already included in broker equity.
            else:
                raise RiskHeld('Unknown journal, correction or corporate action')
        actual = {s: q for s, q in quantities.items() if q != 0}
        if actual != snap['positions']:
            raise RiskHeld('Execution quantities do not reconcile to broker positions')
        if abs(expected_cash - snap['cash']) > Decimal('.01'):
            raise RiskHeld('Unexplained broker cash change; credits/fees cannot be guessed')
        nav = Decimal(baseline['allocation']) + snap['equity'] - Decimal(baseline['opening_equity']) - outside_flows
        if nav <= 0:
            raise RiskHeld('Allocated capital exhausted')
        # Persist observation continuity before financial state. A crash must not
        # allow a previously seen execution to vanish from subsequent history.
        save(integrity_path, digests)
        state = observe(root / 'allocated_risk_state.json', nav=nav, external_flow='0',
            timestamp=snap['timestamp'], snapshot_id=snap['timestamp'], evidence_verified=True, now=snap['now'],
            evidence_digest=history_digest(digests))
        # Atomic full replay replaces the prior private execution snapshot. IDs
        # are broker IDs; raw submission logs never become financial outcomes.
        save(root / 'pilot_executions.json', {'schema': 1, 'observed_at': snap['timestamp'],
            'executions': executions, 'net_fees_by_execution': 'unverified',
            'allocated_nav_from_broker_equity': str(nav), 'unallocated_cash_flows': str(outside_flows)})
        return {'observed_at': snap['timestamp'], 'allocated_nav': str(nav),
                'halts': state['halts'], 'losses': state['last_losses'], 'executions': len(executions)}


def require_current(root, now=None):
    """Final entry gate; neither missing state nor bootstrap implies permission."""
    root = Path(root)
    baseline = read_baseline(root / 'allocation_baseline.json')
    path = root / 'allocated_risk_state.json'
    try:
        if path.is_symlink() or path.stat().st_size > 8192:
            raise ValueError()
        state = json.loads(path.read_text(encoding='utf-8'))
        verified_integrity(root,state)
        t, current = instant(state['last_time']), datetime.now(timezone.utc) if now is None else instant(now)
        if state['schema'] != 1 or state['last_id'] == 'bootstrap' or state['halts'] != [] or not -2 <= (current-t).total_seconds() <= 30:
            raise ValueError()
        for key in ('last_nav', 'units', 'price', 'daily_base', 'weekly_base', 'high_water'):
            number(state[key], True)
        if Decimal(state['high_water']) < Decimal(state['price']):
            raise ValueError()
        if (state['day'], state['week']) != periods(t):
            raise ValueError()
        price = Decimal(state['price'])
        for name, base in (('daily', 'daily_base'), ('weekly', 'weekly_base'), ('drawdown', 'high_water')):
            anchor = Decimal(state[base])
            if (anchor-price)/anchor >= LIMITS[name]:
                raise ValueError()
        if abs(Decimal(state['units']) * price - Decimal(state['last_nav'])) > Decimal('.00000001'):
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError):
        raise RiskHeld('Allocated risk snapshot is stale, halted, corrupt or uninitialized') from None
    return dict(state, account_hash=baseline['account_hash'])


def require_account_identity(root, account):
    baseline = read_baseline(Path(root) / 'allocation_baseline.json')
    if account_values(account)[0] != baseline['account_hash']:
        raise RiskHeld('Current broker account differs from allocated pilot account')


def remaining_loss_budget(state):
    units, price = number(state['units'], True), number(state['price'], True)
    remaining = min(units * (price - number(state[base], True) * (1-LIMITS[name]))
                    for name, base in (('daily','daily_base'), ('weekly','weekly_base'), ('drawdown','high_water')))
    if state['halts'] or remaining <= 0:
        raise RiskHeld('No remaining allocated loss budget')
    return remaining
