"""Independent watchdog, run every minute by a root systemd timer (separate process).
Restarts the live service if it died or its loop froze, and alerts. It never trades."""
import json, os, subprocess, sys, time, urllib.request

DATA = '/home/ubuntu/ponder-live/data'
SVC = 'ponder-live.service'
COOLDOWN = '/var/lib/ponder-watchdog/last_restart'


def sh(*a):
    return subprocess.run(a, capture_output=True, text=True, timeout=30)


def alert(title, text, urgent=True):
    env = {}
    try:
        for line in open(f'{DATA}/web.env'):
            k, _, v = line.strip().partition('=')
            env[k] = v
    except OSError:
        pass
    topic, hook = env.get('NTFY_TOPIC'), env.get('DISCORD_WEBHOOK_URL')
    try:
        if topic:
            urllib.request.urlopen(urllib.request.Request(f'https://ntfy.sh/{topic}', data=text.encode(), method='POST',
                headers={'Title': title, 'Priority': '5' if urgent else '3'}), timeout=6).read(50)
    except Exception:
        pass
    try:
        if hook:
            urllib.request.urlopen(urllib.request.Request(hook, data=json.dumps({'content': f'**{title}**\n{text}'}).encode(),
                headers={'Content-Type': 'application/json', 'User-Agent': 'ponder-watchdog'}, method='POST'), timeout=6).read(50)
    except Exception:
        pass


def main():
    now = time.time()
    active = sh('systemctl', 'is-active', SVC).stdout.strip() == 'active'
    try:
        h = json.load(open(f'{DATA}/health.json'))
        age = now - h['at']
    except Exception:
        h, age = {}, 10**9
    problem = None
    if not active:
        problem = 'service not running'
    elif age > 180:
        problem = f'engine loop stalled ({int(min(age, 99999))}s since last cycle)'
    if problem:
        last = os.path.getmtime(COOLDOWN) if os.path.exists(COOLDOWN) else 0
        if now - last > 240:
            open(COOLDOWN, 'w').write(str(now))
            sh('systemctl', 'restart', SVC)
            prot = h.get('protected')
            alert('Ponder Live watchdog', f"{problem}; restarted. Positions at last check: {h.get('positions', '?')}, "
                  f"stops in place: {prot}. Broker-side stops stay active while the engine is down.")
    elif h.get('positions') and h.get('protected') is False and now - (os.path.getmtime(COOLDOWN + '.unprot') if os.path.exists(COOLDOWN + '.unprot') else 0) > 900:
        open(COOLDOWN + '.unprot', 'w').write(str(now))
        alert('Ponder Live: UNPROTECTED POSITION', 'A position lacks exact stop coverage; engine is attempting a protective stop.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
