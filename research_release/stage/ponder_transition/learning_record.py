"""Append-only research evidence; never a strategy or execution controller."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3


VERSION = 'learning-record-v1'


def packed(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


def stamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Research time must be aware')
    return result.astimezone(timezone.utc)


def metrics(study):
    holdout = study.get('holdout')
    if not holdout:
        return {'status': 'NO_QUALIFIED_CANDIDATE', 'win_rate_pct': None}
    trades = holdout.get('trades', [])
    if holdout.get('trade_details_truncated') or len(trades) != holdout.get('closed_trades'):
        raise ValueError('Complete trade details required for learning')
    profits = [float(row['simulated_net_pnl']) for row in trades]
    if not all(math.isfinite(value) for value in profits):
        raise ValueError('Finite modeled outcomes required')
    initial = float(study['assumptions']['simulated_initial_cash'])
    if not math.isclose(sum(profits), initial * holdout['simulated_return_pct'] / 100, abs_tol=1e-6):
        raise ValueError('Trade ledger does not reconcile to reported simulated return')
    return {
        'status': 'MODELED_NOT_BROKER_FILLS', 'initial_simulated_cash': initial,
        'net_pnl': sum(profits), 'closed_trades': len(profits),
        'wins': sum(value > 0 for value in profits), 'losses': sum(value < 0 for value in profits),
        'break_even': sum(value == 0 for value in profits),
        'win_rate_pct': sum(value > 0 for value in profits) / len(profits) * 100 if profits else None,
        'largest_win': max((value for value in profits if value > 0), default=None),
        'largest_loss': min((value for value in profits if value < 0), default=None),
        'return_pct': holdout['simulated_return_pct'],
        'sampled_drawdown_pct': holdout['sampled_max_drawdown_pct'],
    }


def record_study(study, database, now=None):
    now = now or datetime.now(timezone.utc)
    summary = metrics(study)
    if summary['status'] == 'NO_QUALIFIED_CANDIDATE':
        return {'version': VERSION, 'status': summary['status'], 'new_observations': 0}
    selected = study['selected_for_review']['id']
    symbol = study['symbol']
    end = stamp(study['split']['holdout_end'])
    if end > now or study.get('execution_enabled') is not False or study.get('automatic_promotion') is not False:
        raise ValueError('Completed research-only evidence required')
    trades = study['holdout']['trades']
    policy = digest({'version': study['version'], 'assumptions': study['assumptions'], 'candidate': selected})
    experiment = digest({'dataset': study['dataset_sha256'], 'policy': policy})
    fingerprint = digest(trades)
    path = Path(database)
    if path.is_symlink():
        raise ValueError('Learning database cannot be a symlink')
    with closing(sqlite3.connect(path, timeout=5)) as connection:
        connection.execute('CREATE TABLE IF NOT EXISTS learning_imports (id TEXT PRIMARY KEY, evidence_hash TEXT NOT NULL, recorded_at TEXT NOT NULL)')
        connection.execute('CREATE TABLE IF NOT EXISTS learning_observations (id TEXT PRIMARY KEY, symbol TEXT NOT NULL, candidate TEXT NOT NULL, condition TEXT NOT NULL, entry_at TEXT NOT NULL, exit_at TEXT NOT NULL, pnl REAL NOT NULL, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL)')
        for table in ('learning_imports', 'learning_observations'):
            for action in ('UPDATE', 'DELETE'):
                connection.execute('CREATE TRIGGER IF NOT EXISTS immutable_' + table + '_' + action.lower() + ' BEFORE ' + action + ' ON ' + table + " BEGIN SELECT RAISE(ABORT, 'Research evidence is append-only'); END")
        connection.commit()
        connection.execute('BEGIN IMMEDIATE')
        existing = connection.execute('SELECT evidence_hash FROM learning_imports WHERE id=?', (experiment,)).fetchone()
        if existing and existing[0] != fingerprint:
            raise ValueError('Cached experiment evidence changed; review required')
        added = 0
        if not existing:
            for trade in trades:
                entry, exit_time = stamp(trade['entry_at']), stamp(trade['exit_at'])
                if not stamp(study['split']['holdout_start']) <= entry <= exit_time <= end:
                    raise ValueError('Trade falls outside its observed evaluation window')
                identifier = digest({'symbol': symbol, 'candidate': selected, 'entry': entry.isoformat(), 'exit': exit_time.isoformat()})
                evidence = packed(trade)
                prior = connection.execute('SELECT evidence FROM learning_observations WHERE id=?', (identifier,)).fetchone()
                if prior and prior[0] != evidence:
                    raise ValueError('Overlapping modeled trade changed; manual evidence review required')
                if not prior:
                    connection.execute('INSERT INTO learning_observations VALUES (?,?,?,?,?,?,?,?,?)', (identifier, symbol, selected, trade['entry_condition'], entry.isoformat(), exit_time.isoformat(), trade['simulated_net_pnl'], evidence, now.isoformat()))
                    added += 1
            connection.execute('INSERT INTO learning_imports VALUES (?,?,?)', (experiment, fingerprint, now.isoformat()))
        connection.commit()
        groups = connection.execute('SELECT symbol,candidate,condition,count(*),sum(pnl>0),sum(pnl<0),sum(pnl),count(DISTINCT substr(exit_at,1,7)) FROM learning_observations GROUP BY symbol,candidate,condition ORDER BY symbol,candidate,condition').fetchall()
        count = connection.execute('SELECT count(*) FROM learning_observations').fetchone()[0]
        loss_rows = connection.execute('SELECT symbol,candidate,condition,entry_at,exit_at,pnl FROM learning_observations WHERE symbol=? AND pnl<0 ORDER BY exit_at DESC LIMIT 20', (symbol,)).fetchall()
    conditions = []
    for group in groups:
        asset, candidate, condition, total, wins, losses, pnl, months = group
        conditions.append({
            'symbol': asset, 'candidate': candidate, 'condition': condition,
            'modeled_trades': total, 'wins': wins, 'losses': losses, 'net_modeled_pnl': pnl,
            'distinct_exit_months': months, 'sample_status': 'RESEARCH_REVIEW_ONLY' if total >= 20 and months >= 3 else 'INSUFFICIENT_EVIDENCE',
            'next_experiment': 'Pre-register a condition filter and compare against the unchanged strategy on genuinely new disjoint observations.',
            'uncertainty': 'Association is not causation. Historical reuse, costs and selection bias can explain results.',
            'automatic_change': False,
        })
    return {'version': VERSION, 'status': 'CACHED_REPLAY' if existing else 'EVIDENCE_APPENDED',
            'new_observations': added, 'total_unique_observations': count,
            'conditions': conditions, 'automatic_promotion': False,
            'recent_losses': [dict(zip(('symbol', 'candidate', 'condition', 'entry_at', 'exit_at', 'net_modeled_pnl'), row)) for row in loss_rows],
            'new_data_required_after': end.isoformat()}


def recent_week(dataset, study, *, whole_shares):
    from ponder_transition.research import aware, regime, signal, validate_dataset
    dataset = validate_dataset(dataset)
    bars = dataset['bars']
    last = aware(bars[-1]['open_time']).date()
    monday = last - timedelta(days=last.weekday())
    if last.weekday() < 4:
        monday -= timedelta(days=7)
    following = monday + timedelta(days=7)
    indices = [index for index, row in enumerate(bars) if monday <= aware(row['open_time']).date() < following]
    result = {'start': monday.isoformat(), 'end_exclusive': following.isoformat(), 'session_bars': len(indices),
              'initial_cash': 500.0, 'allocation_fraction': 0.2, 'whole_shares': whole_shares,
              'scope': 'independent_per_symbol_flat_start_research_proxy_not_running_bot',
              'holdout_status': 'RETROSPECTIVE_REPLAY_ALREADY_EXPOSED_DATA', 'orders_submitted': 0}
    candidate = study.get('selected_for_review')
    if not indices or not candidate:
        return dict(result, status='INSUFFICIENT_DATA_OR_NO_QUALIFIED_CANDIDATE')
    if aware(study.get('candidate_selected_before', study['split']['holdout_start'])) > aware(bars[indices[0]]['open_time']):
        raise ValueError('Selected strategy was not frozen before the requested replay week')
    fee = study['assumptions']['fee_bps_per_side'] / 10000
    slip = study['assumptions']['slippage_bps_per_side'] / 10000
    cash, quantity, entry, skipped = 500.0, 0.0, None, 0
    trades = []

    def close(reference, at, reason):
        nonlocal cash, quantity, entry
        fill = reference * (1 - slip)
        exit_fee = quantity * fill * fee
        proceeds = quantity * fill - exit_fee
        cash += proceeds
        gross = quantity * (reference - entry['reference'])
        slip_cost = quantity * ((entry['fill'] - entry['reference']) + (reference - fill))
        fees = entry['fee'] + exit_fee
        pnl = proceeds - entry['cost']
        if not math.isclose(pnl, gross - slip_cost - fees, abs_tol=1e-8):
            raise ValueError('Modeled fees and slippage do not reconcile')
        trades.append({'entry_at': entry['at'], 'exit_at': at, 'quantity': quantity,
                       'gross_pnl': gross, 'fees': fees, 'slippage_cost': slip_cost,
                       'net_pnl': pnl, 'exit_reason': reason, 'entry_condition': entry['condition']})
        quantity, entry = 0.0, None

    for index in indices:
        bar = bars[index]
        history = [row for row in bars[max(0, index - 80):index] if aware(row['available_at']) <= aware(bar['open_time'])]
        wanted = signal(history, candidate)
        if quantity and not wanted:
            close(bar['open'], bar['open_time'], 'next_bar_signal_exit')
        elif not quantity and wanted:
            fill = bar['open'] * (1 + slip)
            budget = min(cash, (cash + quantity * bar['open']) * 0.2)
            proposed = budget / (fill * (1 + fee))
            proposed = math.floor(proposed) if whole_shares else proposed
            if proposed <= 0:
                skipped += 1
                continue
            cost = proposed * fill * (1 + fee)
            entry = {'at': bar['open_time'], 'reference': bar['open'], 'fill': fill, 'cost': cost,
                     'fee': proposed * fill * fee, 'condition': regime(history)}
            quantity = proposed
            cash -= cost
    if quantity:
        final = bars[indices[-1]]
        close(final['close'], final['close_time'], 'modeled_terminal_liquidation')
    return dict(result, status='COMPLETED', final_cash=cash, net_pnl=cash - 500,
                return_pct=(cash / 500 - 1) * 100, trades=trades, closed_trades=len(trades),
                affordability_skips=skipped, fees=sum(row['fees'] for row in trades),
                slippage_cost=sum(row['slippage_cost'] for row in trades))


def enrich_study(study, dataset, database):
    result = dict(study)
    result['performance_summary'] = metrics(study)
    result['learning_record'] = record_study(study, database)
    result['recent_week'] = {'whole_share_500': recent_week(dataset, study, whole_shares=True),
                             'fractional_500_comparator': recent_week(dataset, study, whole_shares=False)}
    return result


def run_learning_study(dataset, database):
    from ponder_transition.research import ASSUMPTIONS, CANDIDATES, VERSION as RESEARCH_VERSION
    from ponder_transition.research import digest as source_digest, run_once, simulate, validate_dataset
    normalized = validate_dataset(dataset)
    dataset_hash = source_digest(normalized)
    policy_hash = source_digest({'version': RESEARCH_VERSION, 'assumptions': ASSUMPTIONS, 'candidates': CANDIDATES})
    path = Path(database)
    if path.is_symlink():
        raise ValueError('Research database cannot be a symlink')
    previous = None
    if path.exists():
        with closing(sqlite3.connect(path, timeout=5)) as connection:
            exists = connection.execute('SELECT 1 FROM experiments WHERE dataset=?', (dataset_hash,)).fetchone()
            previous = connection.execute('SELECT dataset,policy,report FROM experiments WHERE symbol=? ORDER BY holdout_end DESC LIMIT 1', (normalized['symbol'],)).fetchone()
        if exists:
            return enrich_study(run_once(normalized, database), normalized, database)
    if previous is None:
        return enrich_study(run_once(normalized, database), normalized, database)
    prior = json.loads(previous[2])
    prior_count = sum(prior['split'][name] for name in ('training_bars', 'validation_bars', 'holdout_bars'))
    prefix = dict(normalized, bars=normalized['bars'][:prior_count])
    if previous[1] != policy_hash or len(normalized['bars']) <= prior_count or source_digest(prefix) != previous[0]:
        raise ValueError('Changed historical data or policy requires a separately reviewed experiment')
    bars = normalized['bars']
    if stamp(bars[prior_count]['open_time']) <= stamp(prior['split']['holdout_end']):
        raise ValueError('Forward evaluation must not overlap prior outcomes')
    candidate = prior.get('selected_for_review')
    holdout = simulate(bars, prior_count, len(bars), candidate) if candidate else None
    stress = simulate(bars, prior_count, len(bars), candidate, cost_multiplier=2) if candidate else None
    report = dict(prior, observed_at=datetime.now(timezone.utc).isoformat(), dataset_sha256=dataset_hash,
                  status='FORWARD_RESEARCH_SEGMENT', holdout=holdout, double_cost_stress=stress,
                  split={'training_bars': prior_count, 'validation_bars': 0, 'holdout_bars': len(bars) - prior_count,
                         'holdout_start': bars[prior_count]['open_time'], 'holdout_end': bars[-1]['close_time']},
                  selection_frozen_before=prior['split']['holdout_end'],
                  candidate_selected_before=prior.get('candidate_selected_before', prior['split']['holdout_start']),
                  evaluation_scope='New bars only; prior selection frozen; flat segment start and modeled terminal liquidation.',
                  learning_notes=[], candidates=[], cached=False)
    for trade in (holdout or {}).get('trades', []):
        if trade['simulated_net_pnl'] < 0:
            report['learning_notes'].append({'recorded_at': report['observed_at'], 'category': 'simulated_forward_loss',
                                            'candidate': candidate['id'], 'evidence': trade,
                                            'next_experiment': 'Review condition on new disjoint observations; no automatic strategy change.',
                                            'automatic_change': False})
    with closing(sqlite3.connect(path, timeout=5)) as connection:
        connection.execute('BEGIN IMMEDIATE')
        latest = connection.execute('SELECT dataset FROM experiments WHERE symbol=? ORDER BY holdout_end DESC LIMIT 1', (normalized['symbol'],)).fetchone()
        if latest is None or latest[0] != previous[0]:
            raise ValueError('Research progressed concurrently; rerun from current evidence')
        connection.execute('INSERT INTO experiments VALUES (?,?,?,?,?,?)', (dataset_hash, policy_hash, normalized['symbol'], report['split']['holdout_start'], report['split']['holdout_end'], packed(report)))
        connection.commit()
    return enrich_study(report, normalized, database)


def learning_sources(project):
    import re
    sources = []
    for name in ('learning_confidence_latest.json', 'shadow_learning_latest.json'):
        path = Path(project) / 'static/research' / name
        try:
            if path.is_symlink() or path.stat().st_size > 4000000:
                raise ValueError('Unbounded legacy reference')
            raw = path.read_bytes()
            data = json.loads(raw)
            observed = stamp(data['updated_at']).isoformat()
            status = data.get('status')
            if not isinstance(status, str) or not re.fullmatch(r'[A-Za-z0-9 _-]{1,80}', status):
                status = 'UNCLASSIFIED'
            sources.append({'file': name, 'updated_at': observed, 'status': status,
                            'sha256': hashlib.sha256(raw).hexdigest(),
                            'scope': 'legacy_reference_not_verified_trade_performance'})
        except (OSError, ValueError, TypeError, KeyError):
            sources.append({'file': name, 'status': 'UNAVAILABLE', 'scope': 'legacy_reference_not_verified_trade_performance'})
    return sources
