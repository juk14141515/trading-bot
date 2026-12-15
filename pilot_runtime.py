"""Paper-only coordination. Opt-in recovery may submit one guarded partial exit.

Maintenance never enables live trading, submits entries or clears risk holds.
"""
from pathlib import Path
from datetime import datetime, timezone
import time
from process_lock import acquire
from order_safety import require_paper_endpoint
from owned_pilot_orders import inventory
from managed_brackets import register_parent, evaluate_managed_brackets
from allocated_risk import save
from allocation_accounting import refresh
from observed_order_binding import bind_observed
from partial_bracket_recovery import recover_partial_bracket


def _maintain(api, root, base_url, *, allow_cancel=False, now=None):
    root = Path(root)
    result = {'global_entry_hold': True, 'allowed_order_ids': frozenset(), 'error': None}
    try:
        require_paper_endpoint(base_url)
        require_paper_endpoint(str(getattr(api,'_base_url','')))
        bindings=bind_observed(api,root)
        ownership = inventory(api, root)
        registry = root / 'managed_brackets.sqlite3'
        for parent in ownership['parents']:
            register_parent(registry, **parent)
        if registry.exists():
            report = evaluate_managed_brackets(api, registry, api.list_positions(),
                now=now, allow_cancel=allow_cancel, paper_mode_verified=True)
        else:
            report = {'global_entry_hold': False, 'results': [], 'evaluated': 0, 'error': None}
        recoveries=[]
        for row in report.get('results',[]):
            if row['status']=='HOLD_PARTIAL_NEEDS_PROTECTION':
                parent={key:row[key] for key in ('client_order_id','broker_order_id','symbol')}
                recovered=recover_partial_bracket(api,root,parent,registry_path=registry,
                    now=now,paper_mode_verified=True,allow_recovery=allow_cancel)
                recoveries.append(dict(parent,**recovered))
        result.update(global_entry_hold=report['global_entry_hold'] or bindings['entry_hold'],
                      allowed_order_ids=ownership['allowed_order_ids'], management=report,
                      native_symbols=frozenset(row['symbol'] for row in ownership['parents']))
        save(root / 'pilot_maintenance.json', {'observed_at': datetime.now(timezone.utc).isoformat(),
            'paper_only': True, 'entry_hold': result['global_entry_hold'], 'management': report,
            'bindings':bindings,'partial_recoveries':recoveries})
        result['partial_recoveries']=recoveries
    except Exception:
        result.update(global_entry_hold=True, error='PILOT_MAINTENANCE_UNVERIFIED')
    return result


def maintain(api, root, base_url, *, allow_cancel=False, now=None):
    """Serialize discovery/cache/registry operations across scanner and worker."""
    deadline=time.monotonic()+1
    while True:
        try:
            handle=acquire(Path(root)/'.pilot-maintenance.lock')
            break
        except RuntimeError:
            if time.monotonic()>=deadline:
                return {'global_entry_hold':True,'allowed_order_ids':frozenset(),
                        'error':'PILOT_MAINTENANCE_BUSY'}
            time.sleep(.02)
        except Exception:
            return {'global_entry_hold':True,'allowed_order_ids':frozenset(),
                    'error':'PILOT_MAINTENANCE_LOCK_UNVERIFIED'}
    with handle:
        return _maintain(api,root,base_url,allow_cancel=allow_cancel,now=now)


def run_worker(api_factory, root, base_url, stop_event, *, interval=15, on_report=None):
    """Independent worker with its OWN API client, never the scanner session.

    Waits interval seconds between evaluations; network latency adds to that
    interval. Scanner stalls do not delay it. SQLite latches and the runtime
    lock coordinate with entry checks; this is not a real-time guarantee.
    """
    if not .01<=interval<=60:
        raise ValueError('Invalid maintenance interval')
    api=api_factory()
    while not stop_event.is_set():
        report=maintain(api,root,base_url,allow_cancel=True)
        save(Path(root)/'pilot_worker_status.json',{
            'observed_at':datetime.now(timezone.utc).isoformat(),
            'paper_only':True,'entry_hold':report['global_entry_hold'],
            'error':report.get('error')})
        if on_report is not None:
            try:
                on_report(report)
            except Exception:
                pass  # Notification failure never permits entries or retries.
        stop_event.wait(interval)


def reconcile_account(api, root, ownership, now=None):
    if ownership.get('error') is not None:
        raise ValueError('Order ownership unverified; allocation entries held')
    return refresh(api, root, allowed_order_ids=ownership['allowed_order_ids'], now=now)
