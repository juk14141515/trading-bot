"""Live Trading workspace: page at /command/live, API proxied from the localhost-only live service.
The site's session login guards everything here; the live service additionally requires a shared secret."""
import re
import secrets
from pathlib import Path
import requests
from flask import Blueprint, Response, current_app, redirect, render_template, request, session

HERE = Path(__file__).parent
bp = Blueprint('live_proxy', __name__, template_folder=str(HERE / 'live_ui' / 'templates'),
               static_folder=str(HERE / 'live_ui' / 'static'), static_url_path='/live-ui')
UPSTREAM = 'http://127.0.0.1:5051/'
SECRET_FILE = '/home/ubuntu/ponder-live/data/proxy.secret'
ALLOWED = re.compile(r'^api/(status|session|start|pause|clear-review|close-all)$')


def _secret():
    with open(SECRET_FILE) as h:
        return h.read().strip()


@bp.after_request
def _headers(resp):
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


@bp.route('/command/live')
@bp.route('/command/live/')
def page():
    if not session.get('authenticated'):
        return redirect('/login')
    from new_ponder_site.command_center.modules import MODULES
    return render_template('live.html', modules=MODULES, section='live')


@bp.route('/live', defaults={'path': ''})
@bp.route('/live/', defaults={'path': ''})
def legacy(path=""):
    return redirect('/command/live')


@bp.route('/live/<path:path>', methods=['GET', 'POST'])
def live(path):
    if not ALLOWED.match(path):
        return Response('not found', 404)
    if request.method == 'POST':
        if request.headers.get('Origin') != current_app.config.get('COMMAND_ORIGIN', 'https://dashboard.ponderinvestai.com'):
            return Response('forbidden', 403)
        if (request.content_length or 0) > 2048:
            return Response('too large', 413)
    try:
        headers = {'X-Live-Proxy': _secret(), 'Content-Type': 'application/json'}
        if request.headers.get('X-Token'):
            headers['X-Token'] = request.headers['X-Token']
        r = requests.request(request.method, UPSTREAM + path, headers=headers,
                             data=request.get_data() if request.method == 'POST' else None,
                             timeout=15, allow_redirects=False)
    except Exception:
        return Response('{"error":"live service unreachable"}', 502, content_type='application/json')
    return Response(r.content, r.status_code, content_type=r.headers.get('Content-Type', 'application/json'))
