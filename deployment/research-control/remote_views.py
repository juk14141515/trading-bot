import secrets

from flask import abort, jsonify, redirect, render_template, request, send_file, session
from remote_protocol import enqueue, view
from monitor_protocol import ACTIONS as GPU_ACTIONS, enqueue as gpu_enqueue, view as monitor_view


def register(app, database='/srv/ponder-research-control/control.sqlite', monitor_database='/srv/ponder-research-control/monitor.sqlite'):
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
    @app.route('/research/pc/session-upgrade.zip')
    def session_upgrade_download():
        if not session.get('authenticated'):
            return redirect('/login')
        response = send_file('/opt/ponder-research-control/downloads/Ponder-Research-Sessions-Prepared.zip',
                             as_attachment=True, download_name='Ponder-Research-Sessions-Prepared.zip',
                             mimetype='application/zip', conditional=False, max_age=0)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.route('/research/pc/monitor-upgrade.zip')
    def monitor_upgrade_download():
        if not session.get('authenticated'):
            return redirect('/login')
        return send_file('/opt/ponder-research-control/downloads/Ponder-Desktop-Monitor-v1.zip',
                         as_attachment=True, download_name='Ponder-Desktop-Monitor-v1.zip',
                         mimetype='application/zip', conditional=False, max_age=0)

    @app.context_processor
    def research_dashboard_context():
        if request.path == '/' and session.get('authenticated'):
            session.setdefault('research_csrf', secrets.token_urlsafe(32))
            return {'research_dashboard_csrf': session['research_csrf']}
        return {}

    @app.route('/research/pc/gpu-upgrade.zip')
    def gpu_upgrade_download():
        if not session.get('authenticated'):
            return redirect('/login')
        response = send_file('/opt/ponder-research-control/downloads/Ponder-GPU-Research-Candidate.zip',
                             as_attachment=True, download_name='Ponder-GPU-Research-Candidate.zip',
                             mimetype='application/zip', conditional=False, max_age=0)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.route('/research/pc', methods=['GET', 'POST'])
    def research_pc():
        if not session.get('authenticated'):
            return redirect('/login')
        session.setdefault('research_csrf', secrets.token_urlsafe(32))
        error = None
        if request.method == 'POST':
            if request.content_length is None or request.content_length > 2048:
                abort(413)
            if request.headers.get('Origin') != 'https://dashboard.ponderinvestai.com':
                abort(403)
            if not secrets.compare_digest(request.form.get('csrf', ''), session['research_csrf']):
                abort(403)
            try:
                action = request.form.get('action')
                if action in GPU_ACTIONS:
                    gpu_enqueue(monitor_database, action)
                else:
                    enqueue(database, action)
                return redirect('/research/pc', code=303)
            except ValueError as problem:
                error = str(problem)
        return render_template('research_pc.html', node=view(database), monitor=monitor_view(monitor_database), csrf=session['research_csrf'], error=error)

    @app.route('/api/research/pc')
    def research_pc_status():
        if not session.get('authenticated'):
            abort(401)
        result = view(database)
        result['monitor'] = monitor_view(monitor_database)
        return jsonify(result)
