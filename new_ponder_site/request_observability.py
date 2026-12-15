"""Log slow dashboard endpoints without recording credentials or request payloads."""
import time

from flask import g, request


def install(app):
    @app.before_request
    def begin_request_timing():
        g.dashboard_request_started = time.monotonic()

    @app.after_request
    def log_slow_request(response):
        started = getattr(g, 'dashboard_request_started', None)
        if started is not None:
            duration = time.monotonic() - started
            if duration >= 2:
                app.logger.warning('Dashboard slow request endpoint=%s method=%s seconds=%.3f status=%s',
                                   request.endpoint or 'unmatched', request.method, duration, response.status_code)
        return response
