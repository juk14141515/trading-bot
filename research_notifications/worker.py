"""Bounded owner updates with durable per-channel receipts and semantic deduplication."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .delivery import send_discord, send_ntfy
from ponder_team_brief import message_brief
from ponder_attention import signature as attention_signature, receipt as attention_receipt

LINK = 'https://dashboard.ponderinvestai.com/command/team'
ZONE = ZoneInfo('America/Phoenix')


def read(path, limit=2_000_000):
    if path.is_symlink():
        raise ValueError('Symlinked report')
    with path.open('rb') as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Oversized report')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('Invalid report')
    return value


def write(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, sort_keys=True))
    temporary.replace(path)


def clean(value, size=100):
    return ' '.join(str(value).split())[:size].replace('@', '')


def observations(report, now):
    stamp = report.get('last_tick')
    fresh = type(stamp) in (int, float) and 0 <= now - stamp <= 900
    roles = report.get('roles', [])
    if not isinstance(roles, list) or len(roles) > 32:
        roles = []
    seen = {'team': 'fresh' if fresh else 'stale'}
    labels = {}
    for role in roles:
        if not isinstance(role, dict) or not isinstance(role.get('id'), str):
            continue
        identifier = role['id'][:60]
        state = clean(role.get('status', role.get('state', 'waiting')), 40)
        # Timestamps, heartbeat ages, dataset hashes and routine counts are not changes.
        semantic = [state, role.get('headline')]
        if identifier in ('security_analyst', 'qa_tester'):
            semantic.append(role.get('findings'))
        seen[identifier] = hashlib.sha256(json.dumps(semantic, sort_keys=True).encode()).hexdigest()
        labels[identifier] = f"{clean(role.get('name', identifier), 55)}: {state}"
    for experiment in report.get('experiments', [])[:100]:
        if not isinstance(experiment, dict):
            continue
        # Coarse milestones are research evidence, never a recommendation to trade.
        spec = experiment.get('spec', {})
        key = 'experiment:' + hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]
        count = experiment.get('new_matured_events', 0)
        if type(count) is int and count >= 20:
            seen[key] = str(count // 20)
            labels[key] = 'Forward research gained another 20 matured observations; review required'
    return fresh, seen, labels, roles


def tick(report, state, now):
    """Pure policy: one activation, meaningful changes, one weekday 16:15 Phoenix recap."""
    fresh, seen, labels, roles = observations(report, now)
    local = datetime.fromtimestamp(now, ZONE)
    previous = state.get('observed', {})
    changed = set(seen) ^ set(previous)
    changed.update(k for k in seen.keys() & previous.keys() if seen[k] != previous[k])
    pending = set(state.get('changes', [])) | changed
    quiet = local.hour < 7 or local.hour >= 21
    recap = local.weekday() < 5 and (local.hour, local.minute) >= (16, 15)
    recap_key = local.date().isoformat()
    signature=attention_signature(report,now)
    acknowledgement=state.get('_attention_receipt',{})
    if signature!=state.get('attention_signature'):
        state.update(attention_signature=signature,last_attention_reminder=now,attention_reminders=0)
    if state.get('attention_day')!=recap_key:
        state.update(attention_day=recap_key,attention_reminders=0)
    acknowledged=signature and acknowledgement.get('signature')==signature and (acknowledgement.get('acknowledged') is True or acknowledgement.get('snooze_until',0)>now)
    kind = None
    if not state.get('activated'):
        kind = 'activation'
    elif not state.get('pending') and not quiet:
        if recap and state.get('recap') != recap_key:
            kind = 'recap'
        elif pending and now - state.get('last_created', 0) >= 3600:
            kind = 'changes'
        elif signature and not acknowledged and state.get('attention_reminders',0)<3 and now-state.get('last_attention_reminder',now)>=7200:
            kind='reminder'
    if kind:
        lines = []
        if kind == 'activation':
            lines.append('Research team updates are enabled. Meaningful changes plus one weekday afternoon recap; quiet hours 9pm-7am Arizona.')
        elif kind == 'recap':
            lines.append('Weekday research recap (Arizona time).')
        elif kind == 'reminder':
            lines.append('Follow-up: an operational research issue still needs attention. Mark it seen or snooze it at https://dashboard.ponderinvestai.com/command/voice')
            state['last_attention_reminder']=now
            state['attention_reminders']=state.get('attention_reminders',0)+1
        else:
            lines.append('Research team changes since the last update:')
        if kind == 'changes':
            names = [labels[k].split(':')[0] for k in sorted(pending) if k in labels]
            if names:lines.append('Changed: ' + ', '.join(names[:6]))
        brief=message_brief(report,now)
        if kind=='recap' and isinstance(report.get('market_recap'),list):
            lines.extend(brief[:3]);lines.extend(clean(line,300) for line in report['market_recap'][:4])
        else:lines.extend(brief)
        footer = '\nNo trading settings changed.\n' + LINK
        message = '\n'.join(lines)[:1700-len(footer)] + footer
        event = {'id': hashlib.sha256(f'{now}:{kind}:{message}'.encode()).hexdigest(),
                 'kind': kind, 'created_at': now, 'message': message, 'channels': {}}
        state['pending'] = event
        state['activated'] = True
        state['last_created'] = now
        state['last_attention_reminder'] = now
        if recap:
            state['recap'] = recap_key
        pending.clear()
    state['observed'] = seen
    state['changes'] = sorted(pending)
    return state


def run(report_path, state_dir, publish_dir, now=None, senders=None, environ=None,market_report_path=None):
    now = time.time() if now is None else now
    environ = os.environ if environ is None else environ
    senders = senders or {'ntfy': send_ntfy, 'discord': send_discord}
    state_dir.mkdir(parents=True, exist_ok=True)
    publish_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            state = read(state_dir / 'state.json', 200_000)
        except FileNotFoundError:
            state = {}
        try:
            report = read(report_path)
        except (OSError, ValueError):
            report = {}
        market={}
        if market_report_path:
            try:
                market=read(market_report_path,16000)
                if not 0<=now-market.get('at',0)<=180:raise ValueError('Stale market notification report')
                report['market_recap']=market.get('digest_lines',[])
            except (OSError,ValueError,TypeError):market={}
        # Never overwrite a still-pending delivery, even during initial activation.
        if not state.get('pending'):
            state['_attention_receipt']=attention_receipt()
            tick(report, state, now)
            state.pop('_attention_receipt',None)
        else:
            _, seen, _, _ = observations(report, now)
            old = state.get('observed', {})
            changes = {k for k in set(seen) | set(old) if seen.get(k) != old.get(k)}
            state['changes'] = sorted(set(state.get('changes', [])) | changes)
            state['observed'] = seen
        write(state_dir / 'state.json', state)
        event = state.get('pending')
        if event:
            for channel, envkey in [('ntfy', 'NTFY_TOPIC'), ('discord', 'DISCORD_WEBHOOK_URL')]:
                receipt = event['channels'].get(channel, {})
                if receipt.get('status') == 'server_accepted' or receipt.get('attempts', 0) >= 3:
                    continue
                if now - receipt.get('at', -10000) < 600:
                    continue
                attempts = receipt.get('attempts', 0) + 1
                # Persist before sending: a process crash cannot cause an immediate duplicate.
                receipt = {'status': 'unconfirmed', 'attempts': attempts, 'at': now}
                event['channels'][channel] = receipt
                write(state_dir / 'state.json', state)
                try:
                    result = senders[channel](environ.get(envkey), 'Ponder research team', event['message'])
                    receipt.update(status=result['status'], http_status=result.get('http_status'))
                except Exception:
                    receipt['status'] = 'unconfirmed'
                write(state_dir / 'state.json', state)
            if all(r.get('status') == 'server_accepted' or r.get('attempts', 0) >= 3 for r in event['channels'].values()) and len(event['channels']) == 2:
                state['last_event'] = event
                state.pop('pending')
        latest = state.get('pending') or state.get('last_event') or {}
        public = {'at': now, 'policy': 'Meaningful changes + weekday 16:15 recap; America/Phoenix; quiet 21:00–07:00; unseen operational follow-ups every 2h, max 3/day',
                  'summary': latest.get('message', 'No update yet'), 'event_at': latest.get('created_at'),
                  'channels': latest.get('channels', {}), 'pending': bool(state.get('pending')),
                  'device_receipt': 'unconfirmed'}
        if market:public['market_notifications']={key:market.get(key) for key in ('at','summary','event_at','channels','pending','device_receipt','policy','active_issues')}
        write(state_dir / 'state.json', state)
        write(publish_dir / 'latest.json', public)
        return public
