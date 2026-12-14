import re
from datetime import datetime, timezone


SOURCE_POLICIES = (
    ('Market conditions', 'market_intelligence_latest.json', 'intraday', 900, 'Every 10 minutes during the scheduled market window; 15-minute alert limit matches the router.'),
    ('Setup performance', 'setup_performance_latest.json', 'report', 108000, 'After-close and overnight report; overdue after 30 hours.'),
    ('Forward simulations', 'forward_setup_simulations_latest.json', 'report', 108000, 'After-close and overnight report; overdue after 30 hours.'),
    ('Paper validation baseline', 'paper_switch_validation_latest.json', 'baseline', None, 'Dated validation artifact, not a continuously refreshed market feed.'),
    ('Learning notebook', 'learning_lab_latest.json', 'optional', None, 'Optional notebook; absence does not mean the bot is stopped.')
)


def aware(value, assume_utc=False):
    normalized = re.sub(r'(\.\d{6})\d+', r'\1', str(value).replace('Z', '+00:00'))
    result = datetime.fromisoformat(normalized)
    if result.tzinfo is None:
        if not assume_utc:
            raise ValueError('Unknown timestamp timezone')
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def source_health(record, kind, maximum_age, now=None):
    stamp = record.get('generated_at') or record.get('updated_at') or record.get('timestamp')
    result = {'observed_at': stamp, 'age_seconds': None, 'kind': kind, 'status': 'unavailable'}
    if not record:
        result['status'] = 'not configured' if kind == 'optional' else 'unavailable'
        return result
    try:
        age = ((now or datetime.now(timezone.utc)) - aware(stamp)).total_seconds()
        result['age_seconds'] = round(age)
    except (ValueError, TypeError, OverflowError):
        return result
    if age < -30:
        result['status'] = 'future-dated'
    elif kind == 'baseline':
        result['status'] = 'archived baseline'
    elif kind == 'optional':
        result['status'] = 'dated notebook'
    elif maximum_age is not None and age > maximum_age:
        result['status'] = 'overdue' if kind == 'report' else 'stale'
    else:
        result['status'] = 'current report' if kind == 'report' else 'fresh'
    return result


def bot_health(record, now=None):
    result = {'state': str(record.get('trading_state') or 'unknown')[:80],
              'reason': str(record.get('why_not_trading') or record.get('last_skip_reason') or 'No current bot explanation available')[:400],
              'observed_at': None, 'age_seconds': None, 'freshness': 'unavailable'}
    try:
        stamp = aware(record['status_updated_at'], assume_utc=True)
        age = ((now or datetime.now(timezone.utc)) - stamp).total_seconds()
        result.update(observed_at=stamp.isoformat(), age_seconds=round(age),
                      freshness='fresh' if -30 <= age <= 420 else 'future-dated' if age < -30 else 'stale')
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    return result
