from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
import secrets
import threading
import time

from flask import Blueprint, Response, abort, jsonify, redirect, render_template, request, session
import json

from .accounts import AccountMonitor, configuration
from .lab_worker import enqueue, jobs
from .storage import read_json


def register(app, project, monitor_factory=None):
    project = Path(project)
    state = project / "transition_state"
    lab_state = state / "lab"
    blueprint = Blueprint("ponder_transition", __name__, template_folder="templates",
                          static_folder="static", url_prefix="/command/transition")
    lock = threading.Lock()
    cache = {}

    def protected(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            if session.get("authenticated") is not True:
                if request.path.endswith("/api/state") or request.method != "GET":
                    return jsonify(error="Sign in required"), 401
                return redirect("/login")
            return function(*args, **kwargs)
        return wrapped

    def current_account(period):
        with lock:
            profile = configuration(read_json(state / "account.json", 10000))
            key = (period, tuple(sorted(profile.items())))
            if cache.get("key") == key and time.monotonic() - cache.get("time", 0) < 15:
                return cache["value"]
            if monitor_factory is not None:
                value = monitor_factory(profile).snapshot(period)
            elif not profile["enabled"]:
                value = AccountMonitor(profile).snapshot(period)
            else:
                value = read_json(state / "account/latest.json", 4_000_000)
                if value.get("mode") != profile["mode"] or (value.get("identity_verified") and value.get("account_ref") != profile["expected_account_ref"]):
                    raise ValueError("Observer profile changed")
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(value["collected_at"].replace("Z", "+00:00"))).total_seconds()
                if not 0 <= age <= 90:
                    value = dict(value, status="STALE_OBSERVER_REPORT", connected=False, stale=True)
            cache.clear()
            cache.update(key=key, time=time.monotonic(), value=value)
            return value

    @blueprint.after_request
    def private_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @blueprint.get("")
    @blueprint.get("/")
    @protected
    def page():
        session.setdefault("command_csrf", secrets.token_urlsafe(32))
        return render_template("transition.html", csrf=session["command_csrf"])

    @blueprint.get("/api/state")
    @protected
    def status():
        period = request.args.get("period", "1M")
        if period not in ("1D", "1W", "1M", "1A"):
            abort(400)
        try:
            account = current_account(period)
        except Exception:
            account = {"status": "MONITOR_CONFIG_UNAVAILABLE", "execution_enabled": False,
                       "account": None, "positions": None, "open_orders": None, "history": None}
        try:
            lab = read_json(lab_state / "lab_latest.json", 8_000_000)
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(lab["observed_at"].replace("Z", "+00:00"))).total_seconds()
            lab = dict(lab, stale=not 0 <= age <= 86400)
        except Exception:
            lab = {"status": "NO_COMPLETED_LAB_RUN", "studies": [], "gathered_data": [], "stale": True}
        try:
            queue = jobs(lab_state, str(session.get("username") or "dashboard-owner"))
        except Exception:
            queue = None
        return jsonify(schema=1, execution_enabled=False, launch_ready=False,
                       account=account, lab=lab, jobs=queue,
                       scopes={"current_account": "Pinned Alpaca account only",
                               "paper_history": "Preserved separately; never transferred to live positions",
                               "gathered_research": "Source-labelled research, not verified account returns"})

    @blueprint.post("/api/research/run")
    @protected
    def run_research():
        if request.content_length is None or not 1 <= request.content_length <= 1024:
            abort(413)
        if request.headers.get("Origin") != app.config.get("COMMAND_ORIGIN", "https://dashboard.ponderinvestai.com"):
            abort(403)
        token = session.get("command_csrf")
        supplied = request.headers.get("X-CSRF-Token", "")
        if not isinstance(token, str) or not secrets.compare_digest(token, supplied):
            abort(403)
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) != {"request_id"}:
            abort(400)
        try:
            job = enqueue(lab_state, str(session.get("username") or "dashboard-owner"), data["request_id"])
        except (ValueError, TypeError, AttributeError):
            return jsonify(error="Invalid request or research already pending"), 409
        return jsonify(job=job, execution_enabled=False), 202

    @blueprint.get("/api/research/report")
    @protected
    def research_report():
        try:
            report = read_json(lab_state / "lab_latest.json", 8_000_000)
        except Exception:
            return jsonify(error="No completed research report"), 503
        return Response(json.dumps(report, allow_nan=False), mimetype="application/json",
                        headers={"Content-Disposition": 'attachment; filename="ponder-strategy-lab.json"'})

    app.register_blueprint(blueprint)
    return blueprint
