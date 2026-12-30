"""Read-only display of paper decisions and offline validation evidence."""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, jsonify, render_template, request

LABELS = {'WAIT': 'WAIT — preserve capital', 'trend_continuation_v1': 'Trend continuation',
          'trend_pullback_v1': 'Trend pullback'}


def read_record(path):
    try:
        record = json.loads(path.read_text(encoding='utf-8-sig'))
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def age_seconds(value, now):
    try:
        text = str(value).replace('Z', '+00:00')
        text = re.sub(r'\.(\d{6})\d+(?=[+-]\d{2}:\d{2}$|$)', r'.\1', text)
        stamp = datetime.fromisoformat(text)
        if stamp.tzinfo is None:
            return None
        return round((now - stamp).total_seconds())
    except (ValueError, TypeError):
        return None


def build_status(root, now=None):
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    latest = read_record(root / 'paper_switch_data/latest.json')
    report = read_record(root / 'static/research/paper_switch_validation_latest.json')
    decision = latest.get('decision') if isinstance(latest.get('decision'), dict) else {}
    context = latest.get('context') if isinstance(latest.get('context'), dict) else {}
    state = decision.get('state') if isinstance(decision.get('state'), dict) else {}
    expected = report.get('router_sha256')
    try:
        actual = hashlib.sha256((root / 'paper_setup_router.py').read_bytes()).hexdigest()
    except OSError:
        actual = None
    verified = bool(expected and expected == actual)
    selected = str(decision.get('selected', 'unavailable'))
    symbols = decision.get('allowed_symbols') or []
    symbols = [symbol for symbol in symbols if isinstance(symbol, str)] if isinstance(symbols, list) else []
    endpoint = context.get('endpoint')
    paper = endpoint == 'https://paper-api.alpaca.markets'
    source_age = age_seconds(latest.get('scanner_source_timestamp'), now)
    observed_age = age_seconds(context.get('now'), now)
    source_status = 'unavailable'
    if source_age is not None:
        source_status = 'future-dated' if source_age < 0 else 'within 15 minutes' if source_age <= 900 else 'older than 15 minutes'
    return {'generated_at': now.isoformat(), 'available': bool(decision), 'paper_at_last_decision': paper,
            'selected': selected, 'selected_label': LABELS.get(selected, 'Status unavailable'),
            'reason': str(decision.get('reason') or 'No readable paper decision has been logged.'),
            'decision_at': context.get('now'), 'decision_age_seconds': observed_age,
            'scanner_at': latest.get('scanner_source_timestamp'), 'scanner_age_seconds': source_age,
            'scanner_status': source_status, 'market_open_at_decision': context.get('market_open'),
            'confirmations': state.get('confirmations', 0), 'pending': LABELS.get(str(state.get('pending')), 'None'),
            'last_switch': state.get('last_switch'), 'allowed_symbols': symbols,
            'existing_exits_changed': decision.get('existing_exits_changed'),
            'tested_router_matches_disk': verified,
            'verification_label': 'Tested router matches file on disk' if verified else 'Router verification required',
            'report': report,
            'notice': 'Paper entry-filter experiment. Logged state is not a current broker check. A matching file does not prove loaded service behavior. Existing exits retain ownership; performance of the new filters is not established.'}


def register_paper_switching(app, root):
    blueprint = Blueprint('paper_switching', __name__)

    @blueprint.route('/paper-switching')
    def page():
        return render_template('paper_switching.html', paper_switching=build_status(root))

    @blueprint.route('/api/paper-switching')
    def status():
        response = jsonify(build_status(root))
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.context_processor
    def switching_context():
        # Command pages use their own published observations, never this legacy card.
        if request.path.startswith('/command/') or request.path=='/login':return {}
        return {'paper_switching': build_status(root)}

    app.register_blueprint(blueprint)
