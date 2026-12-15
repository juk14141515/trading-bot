import secrets

from flask import abort, jsonify, redirect, render_template, request, session
from remote_protocol import enqueue, view


def register(app, database='/srv/ponder-research-control/control.sqlite'):
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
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
                enqueue(database, request.form.get('action'))
                return redirect('/research/pc', code=303)
            except ValueError as problem:
                error = str(problem)
        return render_template('research_pc.html', node=view(database), csrf=session['research_csrf'], error=error)

    @app.route('/api/research/pc')
    def research_pc_status():
        if not session.get('authenticated'):
            abort(401)
        return jsonify(view(database))
