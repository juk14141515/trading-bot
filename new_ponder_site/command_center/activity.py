import csv
import hashlib
import json
import math
import re
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


def timestamp(value):
    try:
        normalized = re.sub(r'(\.\d{6})\d+', r'\1', str(value).replace('Z', '+00:00'))
        result = datetime.fromisoformat(normalized)
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def public_text(value):
    result = re.sub(r'https?://\S+', '[link omitted]', str(value or '')[:600])
    result = re.sub(r'(?i)(password|secret|api[_-]?key|bearer|token)\s*[=:]\s*\S+', r'\1=[redacted]', result)
    return re.sub(r'[A-Za-z0-9_+/=-]{48,}', '[long value omitted]', result)


def finite(value, maximum=100):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and 0 <= result <= maximum else None
    except (TypeError, ValueError, OverflowError):
        return None


class Activity:
    def __init__(self, root, clock=lambda: datetime.now(timezone.utc)):
        self.root, self.clock = Path(root), clock
        self.lock = threading.Lock()
        self.cached, self.shadow_cached = None, None

    def record(self, name):
        path = self.root / name
        try:
            if path.is_symlink() or path.stat().st_size > 8_000_000:
                raise ValueError('Invalid local source')
            record = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(record, (dict, list)):
                raise ValueError('Invalid JSON source')
            return record, datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(), None
        except (OSError, ValueError, UnicodeError):
            return {}, None, 'Source unavailable or invalid'

    def health(self, observed, seconds):
        stamp = timestamp(observed)
        if stamp is None:
            return {'observed_at': None, 'age_seconds': None, 'freshness': 'unavailable'}
        age = (self.clock()-stamp).total_seconds()
        return {'observed_at': stamp.isoformat(), 'age_seconds': round(age),
                'freshness': 'future-dated' if age < -30 else 'stale' if age > seconds else 'fresh'}

    def events(self):
        path = self.root / 'log.txt'
        events = []
        try:
            if path.is_symlink():
                raise ValueError('Invalid log source')
            with path.open('rb') as stream:
                start = max(0, path.stat().st_size-131072)
                stream.seek(start)
                lines = stream.read(131072).decode('utf-8', errors='replace').splitlines()
            if start:
                lines = lines[1:]
            for line in lines:
                observed, separator, message = line.partition(' | ')
                stamp = timestamp(observed)
                if not separator or stamp is None:
                    continue
                code, detail, symbol = None, None, None
                if message == 'NEW CYCLE':
                    code, detail = 'CYCLE_STARTED', 'Bot decision cycle started'
                elif re.fullmatch(r'SPY trend=(bullish|bearish|neutral|unknown)', message):
                    code, detail, symbol = 'MARKET_GATE', message, 'SPY'
                elif message == 'SKIP BUY | SPY not bullish':
                    code, detail = 'ENTRY_BLOCKED', 'SPY bullish-market entry requirement not met'
                elif message == 'SKIP BUY | market closed':
                    code, detail = 'MARKET_CLOSED', 'Regular market session is closed'
                elif message.startswith('EMERGENCY STOP ACTIVE |'):
                    code, detail = 'EMERGENCY_STOP', 'Emergency stop reported by the bot'
                elif message.startswith('SHADOW V2 |'):
                    code, detail = 'SHADOW_LOGGED', 'Bot shadow-observation hook completed; not proof of evaluated outcomes'
                elif message.startswith(('SHADOW V2 ERROR |', 'METRICS ERROR |', 'BOT ERROR |')):
                    code, detail = 'COMPONENT_ERROR', 'Bot reported a component error; raw details are not exported'
                if code:
                    events.append({'observed_at': stamp.isoformat(), 'code': code, 'symbol': symbol, 'detail': detail,
                                   'id': hashlib.sha256((observed+'\0'+code+'\0'+detail).encode()).hexdigest()[:20]})
            unique = {row['id']: row for row in events}
            return sorted(unique.values(), key=lambda row: row['observed_at'])[-30:], None
        except (OSError, ValueError):
            return [], 'Bot event log unavailable'

    def table_health(self, name):
        path = self.root / 'research_data' / name
        try:
            if path.is_symlink() or path.stat().st_size > 32_000_000:
                raise ValueError('Table too large or invalid')
            counts, rows, old_pending, future_rows = Counter(), 0, 0, 0
            with path.open(newline='', encoding='utf-8-sig') as stream:
                for row in csv.DictReader(stream):
                    rows += 1
                    status = row.get('status') or row.get('evaluation_status') or 'unspecified'
                    status = status if re.fullmatch('[A-Za-z_ -]{1,50}', status) else 'other'
                    counts[status] += 1
                    observed = timestamp(row.get('timestamp'))
                    age = (self.clock()-observed).total_seconds() if observed else None
                    if age is not None and age < -30:
                        future_rows += 1
                    if status.startswith('pending') and age is not None and age > 7*86400:
                        old_pending += 1
                    if rows >= 50000:
                        break
            return {'source': name, 'rows_sampled': rows, 'counts': dict(counts), 'sample_limit_reached': rows >= 50000,
                    'pending_older_than_7_calendar_days': old_pending, 'future_dated_rows': future_rows,
                    'file_modified_at': datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(), 'error': None}
        except (OSError, ValueError, csv.Error, UnicodeError):
            return {'source': name, 'rows_sampled': None, 'counts': {}, 'error': 'Table unavailable or exceeds bounded inspection limit'}

    def shadow(self):
        if self.shadow_cached and time.monotonic()-self.shadow_cached[0] < 30:
            return self.shadow_cached[1]
        sources = []
        for name, cadence, seconds in (
                ('near_miss_tracker_latest.json', 'intraday', 900),
                ('shadow_execution_latest.json', 'intraday recomputation; not new outcome evidence', 900),
                ('shadow_learning_latest.json', 'after-close / overnight', 108000),
                ('near_miss_outcomes_latest.json', 'after-close / overnight', 108000),
                ('learning_confidence_latest.json', 'after-close / overnight', 108000)):
            record, modified, error = self.record('static/research/'+name)
            record = record if isinstance(record, dict) else {}
            sources.append({'name': name, 'cadence': cadence,
                            **self.health(record.get('generated_at') or record.get('updated_at'), seconds),
                            'file_modified_at': modified, 'error': error})
        confidence, modified, error = self.record('static/research/learning_confidence_latest.json')
        confidence = confidence if isinstance(confidence, dict) else {}
        actions = confidence.get('allowed_actions', {})
        actions = actions if isinstance(actions, dict) else {}
        tables = [self.table_health(name) for name in ('shadow_setups.csv', 'near_miss_outcomes.csv')]
        audit, unused, audit_error = self.record('new_ponder_site/command_center/activity_audit.json')
        findings = []
        audited_files = {'bot.py', 'setup_outcome_evaluator.py', 'near_miss_outcome_evaluator.py'}
        for item in audit.get('findings', [])[:5] if isinstance(audit, dict) else []:
            if not isinstance(item, dict) or item.get('source') not in audited_files:
                continue
            path = self.root / item['source']
            try:
                matches = not path.is_symlink() and path.stat().st_size < 2_000_000 and hashlib.sha256(path.read_bytes()).hexdigest() == item.get('sha256')
            except OSError:
                matches = False
            findings.append({'source': item['source'], 'source_matches_audit': matches,
                             'finding': public_text(item.get('finding')) if matches else 'Source changed or unavailable; repeat the static audit before relying on this finding.'})
        result = {'collected_at': self.clock().isoformat(), 'tables': tables, 'sources': sources,
                  'audit_findings': findings,
                  'confidence_label': public_text(confidence.get('learning_confidence') or 'Unavailable'),
                  'declared_auto_apply': actions.get('allow_auto_apply_setup_changes') if type(actions.get('allow_auto_apply_setup_changes')) is bool else None,
                  'validated_trade_outcomes': None,
                  'assessment': 'Collecting observations; validated learning is not established by these counters.',
                  'limitations': ['Pending rows are not evaluated trades. Proxy results are not realized returns.',
                                 'Seven calendar days is a backlog indicator, not proof that a market horizon has matured.',
                                 'Confidence and auto-apply fields are declarations in a report, not runtime guarantees.',
                                 'Repeated report generation does not establish new data, learning or execution quality.']}
        self.shadow_cached = (time.monotonic(), result)
        return result

    def snapshot(self):
        with self.lock:
            if self.cached and time.monotonic()-self.cached[0] < 2:
                return self.cached[1]
            status, modified, error = self.record('bot_status.json')
            status = status if isinstance(status, dict) else {}
            state = status.get('trading_state')
            if state not in ('scanning', 'waiting', 'stopped', 'halted', 'trading', 'running'):
                state = 'unknown'
            scanner, scanner_modified, scanner_error = self.record('top_10_candidates_v2.json')
            observed = None
            rows = scanner if isinstance(scanner, list) else []
            if isinstance(scanner, dict):
                observed = scanner.get('updated_at') or scanner.get('generated_at') or scanner.get('timestamp')
                rows = next((scanner[key] for key in ('candidates','top_candidates','scanner_top','items','rows','data') if isinstance(scanner.get(key),list)),[])
            candidates = []
            for row in rows[:20]:
                if not isinstance(row, dict):
                    continue
                symbol = str(row.get('symbol') or row.get('ticker') or '').upper()
                if not re.fullmatch('[A-Z][A-Z0-9.-]{0,11}', symbol):
                    continue
                score = next((row[key] for key in ('score','final_score','total_score','total') if row.get(key) is not None),None)
                candidates.append({'symbol': symbol, 'score': finite(score), 'origin': 'scanner artifact, not confirmed bot evaluation'})
            events, events_error = self.events()
            current = {'schema_version': 1, 'collected_at': self.clock().isoformat(),
                       'bot': {'state': state, 'reason': public_text(status.get('why_not_trading') or status.get('last_skip_reason') or 'No current explanation available'),
                               **self.health(status.get('status_updated_at'), 420), 'file_modified_at': modified, 'error': error},
                       'events': events, 'events_error': events_error,
                       'scanner': {'candidates': candidates, **self.health(observed,900), 'file_modified_at': scanner_modified,
                                   'timestamp_basis': 'embedded source timestamp' if observed else 'no embedded timestamp; file time is not quote freshness',
                                   'error': scanner_error},
                       'shadow': self.shadow(),
                       'limitations': ['Reads existing bot status and an allowlisted event trail, not internal AI thoughts.',
                                      'Five-second browser updates do not accelerate the bot decision cycle or market-data producers.',
                                      'Scanner rankings are not orders or evidence that the bot evaluated those symbols in this cycle.',
                                      'No raw logs, credentials, environment values or broker requests are returned.']}
            self.cached = (time.monotonic(), current)
            return current
