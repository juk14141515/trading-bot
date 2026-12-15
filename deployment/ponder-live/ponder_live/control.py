"""Persistent Start/Pause state. Default and every failure mode is not-trading."""
import json, os, threading
from datetime import datetime, timezone
from .util import atomic_write_json

PAUSED, RUNNING, REVIEW = 'PAUSED', 'RUNNING', 'REVIEW_REQUIRED'


class StartRefused(Exception):
    pass


class Control:
    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()
        self.on_change = None
        if not os.path.exists(path):
            self._save({'state': PAUSED, 'reason': 'initial state', 'history': []})

    def _load(self):
        try:
            with open(self.path) as handle:
                data = json.load(handle)
            if data.get('state') not in (PAUSED, RUNNING, REVIEW):
                raise ValueError
            return data
        except Exception:
            # Unreadable state is never treated as permission to trade.
            return {'state': REVIEW, 'reason': 'control state unreadable', 'history': []}

    def _save(self, data):
        atomic_write_json(self.path, data)

    def _set(self, state, reason, actor, auto=False):
        with self._lock:
            data = self._load()
            data['history'] = (data.get('history', []) + [{
                'at': datetime.now(timezone.utc).isoformat(), 'from': data['state'],
                'to': state, 'reason': reason, 'actor': actor}])[-200:]
            data.update(state=state, reason=reason, auto_pause=bool(auto and state == PAUSED),
                        since=datetime.now(timezone.utc).isoformat())
            self._save(data)
            if self.on_change:
                try:
                    self.on_change(state, reason, actor)
                except Exception:
                    pass

    def read(self):
        with self._lock:
            return self._load()

    @property
    def state(self):
        return self.read()['state']

    def pause(self, reason='manual pause', actor='operator', auto=False):
        with self._lock:
            if self.state != REVIEW:          # never downgrade review to plain pause
                self._set(PAUSED, reason, actor, auto)

    def auto_resume(self, max_age_h):
        """Only a system-initiated market/health pause can be undone by the system, and only briefly."""
        with self._lock:
            d = self._load()
            if d['state'] != PAUSED or not d.get('auto_pause'):
                return False
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(d['since'])).total_seconds() / 3600
            if age > max_age_h:
                return False
            self._set(RUNNING, 'auto-resumed after conditions recovered', 'system')
            return True

    def require_review(self, reason, actor='system'):
        with self._lock:
            self._set(REVIEW, reason, actor)

    def clear_review(self, checks_ok, actor='operator'):
        """Review -> PAUSED only. Starting is a separate, second action."""
        with self._lock:
            if self.state != REVIEW:
                return
            if not checks_ok:
                raise StartRefused('Checks must pass before review can be cleared')
            self._set(PAUSED, 'review cleared by operator', actor)

    def start(self, checks_ok, actor='operator'):
        with self._lock:
            if self.state == REVIEW:
                raise StartRefused('Review required: clear the review first')
            if not checks_ok:
                raise StartRefused('Start refused: checks failing')
            self._set(RUNNING, 'started by operator', actor)
