import math
from datetime import datetime, timedelta, timezone


def aware_time(value):
    try:
        result = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return result.astimezone(timezone.utc) if result.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def outcome_summary(evaluations):
    accepted = []
    for row in evaluations:
        if row.get('outcome_definition') != 'bounded_5m_close_proxy':
            continue
        due = aware_time(row.get('due_at'))
        closed = aware_time(row.get('bar_closed_at'))
        evaluated = aware_time(row.get('evaluated_at'))
        if not all((due, closed, evaluated)) or not due <= closed <= due + timedelta(minutes=5) or closed > evaluated:
            continue
        try:
            entry, exit_price, value = (float(row[key]) for key in ('entry_reference_price', 'exit_reference_price', 'return_pct'))
            if not all(math.isfinite(number) for number in (entry, exit_price, value)) or min(entry, exit_price) <= 0:
                continue
            if not math.isclose(value, (exit_price / entry - 1) * 100, abs_tol=.001):
                continue
        except (KeyError, ValueError, TypeError):
            continue
        accepted.append(value)
    return {
        'bounded_proxy_records': len(accepted),
        'excluded_legacy_or_invalid_records': len(evaluations) - len(accepted),
        'win_rate_pct': 100 * sum(value > 0 for value in accepted) / len(accepted) if accepted else None,
        'average_return_pct': sum(accepted) / len(accepted) if accepted else None,
        'helped': sum(value >= .4 for value in accepted),
        'hurt': sum(value <= -.4 for value in accepted),
        'neutral': sum(-.4 < value < .4 for value in accepted),
        'eligible_for_performance_tuning': False,
        'metric_basis': 'timestamp-checked price proxies, before costs; not fills or independent trades',
    }


def select_horizon_close(bars, due_at, now):
    if due_at.tzinfo is None or now.tzinfo is None:
        raise ValueError('Outcome timestamps must be timezone-aware')
    valid = []
    for opened_at, price in bars:
        try:
            price = float(price)
            if opened_at.tzinfo is not None and math.isfinite(price) and price > 0:
                valid.append((opened_at, price))
        except (ValueError, TypeError, AttributeError):
            continue
    for opened_at, price in sorted(valid, key=lambda row: row[0]):
        closed_at = opened_at + timedelta(minutes=5)
        price = float(price)
        if due_at <= closed_at <= due_at + timedelta(minutes=5) and closed_at <= now:
            if math.isfinite(price) and price > 0:
                return {'price': price, 'bar_closed_at': closed_at.isoformat()}
    return None
