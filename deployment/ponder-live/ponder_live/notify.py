"""Alerts to ntfy and/or Discord. Never blocks trading, never raises, de-duplicates repeats."""
import json, os, threading, time, urllib.request


class Notifier:
    def __init__(self, ntfy_topic=None, discord_url=None, dedupe_s=600):
        self.ntfy, self.discord, self.dedupe_s = ntfy_topic, discord_url, dedupe_s
        self._seen = {}
        self.log_path = os.environ.get('PONDER_NOTIFY_LOG') or None

    @classmethod
    def from_env(cls):
        return cls(os.environ.get('NTFY_TOPIC') or None, os.environ.get('DISCORD_WEBHOOK_URL') or None)

    def send(self, title, text, urgent=False):
        key = title + text[:80]
        now = time.time()
        if now - self._seen.get(key, 0) < self.dedupe_s:
            return
        self._seen[key] = now
        threading.Thread(target=self._send, args=(title, text, urgent), daemon=True).start()

    def send_now(self, title, text, urgent=False):
        return self._send(title, text, urgent)

    def _send(self, title, text, urgent):
        res = {}
        try:
            if self.ntfy:
                req = urllib.request.Request(f'https://ntfy.sh/{self.ntfy}', data=text.encode(), method='POST',
                                             headers={'Title': title, 'Priority': '5' if urgent else '3'})
                urllib.request.urlopen(req, timeout=6).read(100)
                res['ntfy'] = 'ok'
        except Exception as e:
            res['ntfy'] = 'error: %s' % type(e).__name__
        try:
            if self.discord:
                req = urllib.request.Request(self.discord, data=json.dumps({'content': f'**{title}**\n{text}'}).encode(),
                                             headers={'Content-Type': 'application/json', 'User-Agent': 'ponder-live'}, method='POST')
                urllib.request.urlopen(req, timeout=6).read(100)
                res['discord'] = 'ok'
        except Exception as e:
            res['discord'] = 'error: %s' % type(e).__name__
        if self.log_path:
            try:
                with open(self.log_path, 'a') as f:
                    f.write(json.dumps({'t': time.strftime('%Y-%m-%d %H:%M:%S'), 'title': title, 'result': res}) + '\n')
            except Exception:
                pass
        return res
