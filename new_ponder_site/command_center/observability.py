from functools import wraps
import json
from pathlib import Path
import time

from flask import jsonify, redirect, render_template, session

from .modules import MODULES


def read_security(path=Path('/var/lib/ponder-security/status.json')):
    try:
        if path.stat().st_size > 65536:
            raise ValueError('Oversized security report')
        record = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(record, dict) or record.get('version') != 1:
            raise ValueError('Unsupported report')
        stamp = record.get('checked_at')
        fresh = type(stamp) in (int, float) and 0 <= time.time() - stamp < 180
        return {'available': True, 'fresh': fresh, 'report': record}
    except (OSError, ValueError, TypeError):
        return {'available': False, 'fresh': False, 'report': None}


def register_observability(blueprint, provider):
    def protected(function):
        @wraps(function)
        def wrapper(*args, **kwargs):
            if not session.get('authenticated'):
                return jsonify(error='Sign in required'), 401
            response = jsonify(function(*args, **kwargs))
            response.headers['Cache-Control'] = 'private, no-store'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            return response
        return wrapper

    def desktop():
        try:
            sensor = provider.sensor_view()
            worker = provider.worker_view()
            sample = sensor.get('sample') or {}
            telemetry = worker.get('telemetry') or {}
            research = telemetry.get('research') or {}
            return {'online': sensor.get('online') is True, 'seen': sensor.get('seen'),
                    'sample': {key: sample.get(key) for key in ('sampled_at', 'hardware', 'gpus', 'gpu_job', 'session', 'diagnostics', 'errors')},
                    'worker': {'online': worker.get('online') is True, 'state': telemetry.get('state'),
                               'queue': telemetry.get('queue'), 'phase': research.get('phase'), 'guard': research.get('guard')}}
        except (OSError, ValueError, TypeError, KeyError):
            return {'online': False, 'seen': None, 'sample': {}, 'worker': {}}

    @blueprint.route('/monitor', defaults={'section': 'monitor'})
    @blueprint.route('/security', defaults={'section': 'security'})
    def watch_page(section):
        if not session.get('authenticated'):
            return redirect('/login')
        response = render_template('observability.html', section=section, modules=MODULES,
                                   title='Monitor' if section == 'monitor' else 'Security')
        from flask import make_response
        response = make_response(response)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Frame-Options'] = 'DENY'
        return response

    @blueprint.route('/api/monitor')
    @protected
    def monitor_state():
        return {'collected_at': time.time(), 'desktop': desktop()}

    @blueprint.route('/api/security')
    @protected
    def security_state():
        return {'collected_at': time.time(), 'desktop': desktop(), 'server': read_security(),
                'web_login_audit': 'not_connected', 'camera_inventory': 'not_connected'}
