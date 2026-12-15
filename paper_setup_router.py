"""Paper-only entry-filter experiment; existing broker/risk/exit code owns orders."""

import json
import math
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

VERSION = 'paper-entry-filters-v1'
WAIT = 'WAIT'
PROFILES = ('trend_continuation_v1', 'trend_pullback_v1')
ROOT = Path(__file__).resolve().parent


def aware(value):
    text = str(value).replace('Z', '+00:00')
    text = re.sub(r'\.(\d{6})\d+(?=[+-]\d{2}:\d{2}$|$)', r'.\1', text)
    result = datetime.fromisoformat(text)
    if result.tzinfo is None:
        raise ValueError('timestamp missing timezone')
    return result.astimezone(timezone.utc)


def profile_for(row):
    try:
        pullback, extension, trend = [float(row[key]) for key in
                                      ('pullback_from_sma5_pct', 'extension_from_sma20_pct', 'trend_score')]
        if not all(math.isfinite(value) for value in (pullback, extension, trend)):
            return None
        if not 0 < extension <= 12 or trend < 70:
            return None
        if -4 < pullback < -1:
            return 'trend_pullback_v1'
        if -1 <= pullback <= 2.5:
            return 'trend_continuation_v1'
    except (KeyError, TypeError, ValueError):
        pass
    return None


def decide(candidates, feed, context, previous):
    state = dict(previous)
    current = state.get('selected', WAIT)
    result = {'version': VERSION, 'paper_only': True, 'selected': current, 'allowed_symbols': [],
              'matches': {}, 'reason': '', 'state': state, 'existing_exits_changed': False}
    try:
        if context['endpoint'].rstrip('/') != 'https://paper-api.alpaca.markets':
            raise ValueError('not the paper endpoint')
        now, source = aware(context['now']), aware(feed['updated_at'])
        if not 0 <= (now - source).total_seconds() <= 900:
            raise ValueError('scanner feed stale or future-dated')
        if context['market_open'] is not True or context['market_trend'] != 'bullish':
            raise ValueError('market closed or SPY not bullish')
        if context['open_order_count'] != 0:
            raise ValueError('pending orders: wait for reconciliation')
        if state.get('last_source') and source < aware(state['last_source']):
            raise ValueError('scanner source time moved backward')
        source_rows = {}
        for row in feed.get('scanner_top', []):
            symbol = row.get('symbol')
            if symbol in source_rows:
                raise ValueError('duplicate symbol in scanner feed')
            source_rows[symbol] = row
        groups = {profile: [] for profile in PROFILES}
        for candidate in candidates:
            symbol = candidate.get('symbol')
            score = float(candidate.get('score', 0))
            if candidate.get('trend') != 'bullish' or not math.isfinite(score):
                continue
            profile = profile_for(source_rows.get(symbol, {}))
            if profile:
                groups[profile].append((symbol, score))
        result['matches'] = {key: [symbol for symbol, score in values] for key, values in groups.items()}
        ranks = {key: sum(score for symbol, score in values) / len(values) for key, values in groups.items() if values}
        if not ranks:
            raise ValueError('no candidates match either entry filter')
        desired = max(ranks, key=lambda key: (ranks[key], key == current, key))
        new_observation = state.get('last_source') != source.isoformat()
        state['last_source'] = source.isoformat()
        if context['position_count'] > 0:
            result['reason'] = 'profile frozen while positions exist; existing exits remain active'
        elif desired == current:
            state.update(pending=None, confirmations=0)
            result['reason'] = 'retaining current eligible profile'
        else:
            if new_observation:
                count = state.get('confirmations', 0) + 1 if state.get('pending') == desired else 1
                state.update(pending=desired, confirmations=count)
            if state.get('confirmations', 0) < 3:
                result['reason'] = 'waiting for three distinct scanner updates'
            elif state.get('last_switch') and (now - aware(state['last_switch'])).total_seconds() < 3600:
                result['reason'] = 'one-hour switch cooldown'
            elif current in ranks and ranks[desired] < ranks[current] + 5:
                result['reason'] = 'candidate-score advantage below five points'
            else:
                current = desired
                state.update(selected=current, last_switch=now.isoformat(), pending=None, confirmations=0)
                result['reason'] = 'automatic paper entry-filter switch'
        result['selected'] = current
        result['allowed_symbols'] = [symbol for symbol, score in groups.get(current, [])]
        return result
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as error:
        state.update(pending=None, confirmations=0)
        result['reason'] = 'BLOCKED: ' + str(error)
        return result


def route_entries(candidates, market_trend, api, endpoint):
    directory = ROOT / 'paper_switch_data'
    directory.mkdir(exist_ok=True)
    clock = api.get_clock()
    context = {'now': str(clock.timestamp), 'market_open': clock.is_open, 'market_trend': market_trend,
               'endpoint': str(endpoint), 'position_count': len(api.list_positions()),
               'open_order_count': len(api.list_orders(status='open', limit=500))}
    feed = json.loads((ROOT / 'static/research/market_intelligence_latest.json').read_text())
    with closing(sqlite3.connect(directory / 'decisions.sqlite3', timeout=3)) as connection, connection:
        connection.execute('CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)')
        connection.execute('CREATE TABLE IF NOT EXISTS decisions (id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, payload TEXT NOT NULL)')
        connection.execute('BEGIN IMMEDIATE')
        prior = connection.execute('SELECT payload FROM state WHERE id=1').fetchone()
        result = decide(candidates, feed, context, json.loads(prior[0]) if prior else {})
        event = {'context': context, 'scanner_source_timestamp': feed.get('updated_at'),
                 'candidates': candidates, 'scanner_rows': feed.get('scanner_top', []), 'decision': result}
        connection.execute('INSERT INTO decisions VALUES (?, ?, ?)', (uuid4().hex, context['now'], json.dumps(event, allow_nan=False)))
        connection.execute('INSERT OR REPLACE INTO state VALUES (1, ?)', (json.dumps(result['state']),))
    temporary = directory / 'latest.tmp'
    temporary.write_text(json.dumps(event, indent=2, allow_nan=False))
    temporary.replace(directory / 'latest.json')
    return result


def order_tag(setup):
    code = {'trend_continuation_v1': 'tc', 'trend_pullback_v1': 'tp'}.get(setup, 'base')
    return f'ps1-{code}-{uuid4().hex}'
