"""Append-only research tracking. No broker credentials or order access."""

import csv
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from horizon_validation import outcome_summary

ROOT = Path('/home/ubuntu/trading-bot')
DATA = Path(__file__).resolve().parent / 'switching_tracker_data'
FILES = ('shadow_setups.csv', 'etf_setups.csv', 'gap_setups.csv', 'largecap_pullback_setups.csv',
         'smallcap_setups.csv', 'daytrade_setups.csv', 'earnings_reaction_setups.csv', 'ipo_setups.csv')
FEEDS = ('market_intelligence_latest.json', 'rotation_engine_latest.json', 'sell_intelligence_latest.json',
         'shadow_learning_latest.json', 'rotation_performance_latest.json', 'setup_performance_latest.json',
         'forward_setup_simulations_latest.json', 'day_trade_shadow_sector_latest.json')


def record_snapshot(connection, source, payload, observed_at):
    encoded = json.dumps(payload, sort_keys=True, allow_nan=False)
    digest = hashlib.sha256((source + '\n' + encoded).encode()).hexdigest()
    connection.execute('INSERT OR IGNORE INTO observations VALUES (?, ?, ?, ?)',
                       (digest, source, observed_at, encoded))


def initialize(connection):
    connection.execute('CREATE TABLE IF NOT EXISTS observations (id TEXT PRIMARY KEY, source TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS cycles (observed_at TEXT PRIMARY KEY, payload TEXT NOT NULL)')


def main():
    DATA.mkdir(exist_ok=True)
    observed_at = datetime.now(timezone.utc).isoformat()
    errors = []
    counts = {}
    with sqlite3.connect(DATA / 'observations.sqlite3', timeout=30) as connection:
        initialize(connection)
        for name in FILES:
            path = ROOT / 'research_data' / name
            if not path.exists():
                errors.append(f'missing:{name}')
                continue
            with path.open(newline='') as handle:
                for row in csv.DictReader(handle):
                    record_snapshot(connection, name, row, observed_at)
        learning_log = ROOT / 'learning_shadow_log.csv'
        if learning_log.exists():
            with learning_log.open(newline='') as handle:
                for row in csv.DictReader(handle):
                    record_snapshot(connection, 'learning_shadow_log.csv', row, observed_at)
        history = ROOT / 'research_data/day_trade_shadow_signals.jsonl'
        if history.exists():
            with history.open() as handle:
                for line in handle:
                    try:
                        record_snapshot(connection, 'day_trade_signal_history', json.loads(line), observed_at)
                    except (ValueError, TypeError):
                        errors.append('invalid:day_trade_signal_history')
        feed_summaries = {}
        for name in FEEDS:
            path = ROOT / 'static/research' / name
            if not path.exists():
                errors.append(f'missing:{name}')
                continue
            payload = json.loads(path.read_text())
            record_snapshot(connection, name, payload, observed_at)
            feed_summaries[name] = {'source_timestamp': payload.get('updated_at') or payload.get('generated_at') or payload.get('timestamp'),
                                    'summary': payload.get('summary') or payload.get('learning_summary'),
                                    'setup_labels': list(payload.get('setups', {}))}
        latest = ROOT / 'static/research/day_trade_shadow_outcomes_latest.json'
        evaluations = []
        if latest.exists():
            payload = json.loads(latest.read_text())
            evaluations = payload.get('evaluations', [])
            for row in evaluations:
                record_snapshot(connection, 'day_trade_outcomes', row, observed_at)
        regime_path = ROOT / 'static/research/market_regime_filter_latest.json'
        regime = json.loads(regime_path.read_text()) if regime_path.exists() else {}
        regime = {key: regime.get(key) for key in ('updated_at', 'regime', 'regime_score')}
        record_snapshot(connection, 'market_regime', regime, observed_at)
        for source, count in connection.execute('SELECT source, count(*) FROM observations GROUP BY source'):
            counts[source] = count
        quality = outcome_summary(evaluations)
        decisions = connection.execute("SELECT count(*) FROM observations WHERE source='bot_candidate_cycle'").fetchone()[0]
        report = {'observed_at': observed_at, 'status': 'collecting', 'orders_enabled': False,
                  'mode': 'research_only', 'source_snapshot_counts': counts,
                  'bot_candidate_cycles': decisions, 'outcome_quality': quality,
                  'market_regime': regime, 'errors': errors,
                  'source_reported_summaries': feed_summaries,
                  'learning_status': 'collect_and_validate_only; no automatic parameter promotion',
                  'limitations': ['Counts are unique content snapshots, not independent trades.',
                                 'Backfill and forward records remain separated by source.',
                                 'No paper strategy is promoted merely because more data arrived.']}
        connection.execute('INSERT INTO cycles VALUES (?, ?)', (observed_at, json.dumps(report)))
    temporary = DATA / 'latest.tmp'
    temporary.write_text(json.dumps(report, indent=2))
    temporary.replace(DATA / 'latest.json')
    print(json.dumps({'status': report['status'], 'snapshots': sum(counts.values()), 'bot_candidate_cycles': decisions,
                      'bounded_outcomes': quality['bounded_proxy_records'], 'orders_enabled': False}))


def record_bot_candidates(candidates, market_trend, positions, switching_execution_enabled=False):
    DATA.mkdir(exist_ok=True)
    observed_at = datetime.now(timezone.utc).isoformat()
    payload = {'observed_at': observed_at, 'market_trend': market_trend,
               'position_symbols': [position.symbol for position in positions],
               'candidates': candidates, 'execution_strategy': 'paper_entry_filter_experiment' if switching_execution_enabled else 'current_bot_baseline',
               'switching_execution_enabled': switching_execution_enabled}
    with sqlite3.connect(DATA / 'observations.sqlite3', timeout=2) as connection:
        initialize(connection)
        record_snapshot(connection, 'bot_candidate_cycle', payload, observed_at)


if __name__ == '__main__':
    main()

