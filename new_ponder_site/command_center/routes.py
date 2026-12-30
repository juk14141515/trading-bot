import json
import secrets
from functools import wraps
from pathlib import Path

from flask import Blueprint, Response, abort, jsonify, redirect, render_template, request, session, url_for

from paper_commands import Queue
from .data import Data, read_record, CollectionBusy
from .modules import LEGACY, MODULES, PANELS
from .preferences import Preferences
from .activity import Activity


def register(app, root, archive=None, worker_view=None, sensor_view=None, compute_action=None):
    root = Path(root)
    directory = root / 'command_center_data'
    directory.mkdir(exist_ok=True)
    provider = Data(root, archive, worker_view, sensor_view)
    preferences = Preferences(directory / 'preferences.sqlite')
    controls = Queue(directory / 'paper_commands.sqlite')
    activity = Activity(root)
    blueprint = Blueprint('command_center', __name__, template_folder='templates', static_folder='static', url_prefix='/command')
    app.extensions['command_center'] = {'provider': provider, 'preferences': preferences, 'controls': controls}

    def protected(function):
        @wraps(function)
        def wrapper(*args, **kwargs):
            if not session.get('authenticated'):
                return jsonify(error='Sign in required'), 401
            return function(*args, **kwargs)
        return wrapper

    def mutation():
        if request.content_length is None or request.content_length > 70000:
            abort(413)
        if request.headers.get('Origin') != app.config.get('COMMAND_ORIGIN', 'https://dashboard.ponderinvestai.com'):
            abort(403)
        token = request.headers.get('X-CSRF-Token', '')
        if not session.get('command_csrf') or not secrets.compare_digest(token, session['command_csrf']):
            abort(403)

    def owner():
        return str(session.get('username') or 'dashboard-owner')

    @blueprint.route('/')
    def home():
        return redirect(url_for('command_center.page', section='overview'))

    @blueprint.route('/<section>')
    def page(section):
        if section not in {module['id'] for module in MODULES}:
            abort(404)
        if not session.get('authenticated'):
            return redirect('/login')
        session.setdefault('command_csrf', secrets.token_urlsafe(32))
        return render_template('command_center.html', section=section, modules=MODULES, panels=PANELS,
                               csrf=session['command_csrf'], settings=preferences.get(owner()),
                               preview=read_record(directory / 'ui.json').get('active') is not True)

    @blueprint.route('/api/state')
    @protected
    def state():
        period = request.args.get('period', '1M')
        if period not in ('1D', '1W', '1M', '1A'):
            return jsonify(error='Invalid chart period'), 400
        section = request.args.get('section', 'paper')
        if section not in {module['id'] for module in MODULES}:return jsonify(error='Invalid workspace'),400
        try:current = dict(provider.collect(period, include_broker=section in ('overview','paper')))
        except CollectionBusy:
            response=jsonify(error='Observation refresh already in progress. Try again shortly.');response.status_code=503
            response.headers['Retry-After']='2';return response
        current['paper_controls'] = controls.state()
        return jsonify(current)

    @blueprint.route('/api/layouts', methods=['GET', 'PUT'])
    @protected
    def layouts():
        if request.method == 'GET':
            return jsonify(preferences.get(owner()))
        mutation()
        payload = request.get_json(silent=True) or {}
        try:
            return jsonify(preferences.put(owner(), payload.get('settings'), payload.get('revision')))
        except (ValueError, TypeError, KeyError):
            return jsonify(error='Invalid settings or settings changed on another device. Reload and try again.'), 409

    @blueprint.route('/api/activity')
    @protected
    def activity_feed():
        response = jsonify(activity.snapshot())
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @blueprint.route('/api/paper/preview', methods=['POST'])
    @protected
    def paper_preview():
        mutation()
        payload = request.get_json(silent=True) or {}
        targets = payload.get('targets', [])
        if not isinstance(targets, list) or len(targets) > 500 or any(not isinstance(value, str) or len(value) > 100 for value in targets):
            return jsonify(error='Invalid targets'), 400
        try:
            return jsonify(controls.preview(owner(), payload.get('action'), provider.action_snapshot(), targets))
        except Exception:
            return jsonify(error='Preview unavailable. Verify executor connection, paper account, market hours and selected targets.'), 409

    @blueprint.route('/api/paper/confirm', methods=['POST'])
    @protected
    def paper_confirm():
        mutation()
        payload = request.get_json(silent=True) or {}
        try:
            identifier = controls.submit(owner(), payload.get('token'), payload.get('confirmation'))
            return jsonify(id=identifier, status='requested'), 202
        except (ValueError, TypeError):
            return jsonify(error='Action could not be queued. Refresh the preview or wait for the current command.'), 409

    @blueprint.route('/api/compute', methods=['POST'])
    @protected
    def compute():
        mutation()
        action = (request.get_json(silent=True) or {}).get('action')
        if action not in ('start', 'pause', 'resume', 'stop', 'gpu_test', 'gpu_run_queue', 'gpu_stop', 'session_balanced', 'session_intensive', 'session_pause', 'session_resume', 'session_stop') or compute_action is None:
            return jsonify(error='Research control unavailable'), 409
        try:
            return jsonify(id=compute_action(action), status='requested'), 202
        except ValueError as error:
            return jsonify(error=str(error)), 409

    @app.route('/api/context')
    @protected
    def context():
        try:result = provider.context(controls.state(), request.args.get('include_processes') == '1')
        except CollectionBusy:
            response=jsonify(error='Observation refresh already in progress. Try again shortly.');response.status_code=503
            response.headers['Retry-After']='2';return response
        result['bot_activity'] = activity.snapshot()
        if request.args.get('format') == 'markdown':
            text = '# Ponder system context\n\nCollected: ' + result['collected_at'] + '\n\n```json\n' + json.dumps(result, indent=2, ensure_ascii=False) + '\n```\n'
            response = Response(text, mimetype='text/markdown')
            response.headers['Content-Disposition'] = 'attachment; filename="ponder-context.md"'
        else:
            response = jsonify(result)
            if request.args.get('download') == '1':
                response.headers['Content-Disposition'] = 'attachment; filename="ponder-context.json"'
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.before_request
    def command_navigation():
        if request.method == 'GET' and request.path in LEGACY and read_record(directory / 'ui.json').get('active') is True:
            if not session.get('authenticated'):
                return redirect('/login')
            return redirect(url_for('command_center.page', section=LEGACY[request.path]), code=302)
        return None

    from .observability import register_observability
    register_observability(blueprint, provider)
    app.register_blueprint(blueprint)
    from .ponder_transition.web import register as register_transition
    register_transition(app, root)
