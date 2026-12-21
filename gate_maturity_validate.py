"""Offline candidate validation against a verified private snapshot; never live data writes.

Usage: python gate_maturity_validate.py SNAPSHOT --calendar FILE --output FILE
The candidate package is explicitly imported from deployment/, not the running engine.
"""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from gate_audit.analysis import verify_snapshot, legacy_summary, number


def validate(snapshot, calendar_path):
    snapshot = Path(snapshot)
    metadata = verify_snapshot(snapshot)
    candidate = Path(__file__).resolve().parent/'deployment'/'ponder-live'
    sys.path.insert(0, str(candidate))
    from ponder_live import dataset, promotion
    from ponder_live.evidence import Evidence, LIVE_LIKE
    from ponder_live.maturity import Calendar
    if not Path(dataset.__file__).resolve().is_relative_to(candidate):
        raise ValueError('Unexpected research package already imported')
    payload = json.loads(Path(calendar_path).read_text())
    as_of = max(metadata['captured_at'], payload['fetched_at'])
    cal = Calendar(payload, as_of)
    rows = list(csv.DictReader((snapshot/'live/data/research/events.csv').open()))
    legacy = [r for r in rows if r['valid']=='1' and r['family'] in LIVE_LIKE and number(r['bracket_5d']) is not None]
    legacy_ids = {r['event_id'] for r in legacy}
    key = lambda r:(r['ts_utc'],r['session'],r['symbol'],r['family'],float(r['bracket_5d']))
    ordered = sorted(legacy, key=key)
    boundary = key(ordered[int(len(ordered)*.6)]) if ordered else None
    bars = {}
    for path in (snapshot/'live/data/research/bars').glob('*.json'):
        record = json.loads(path.read_text())
        dates = [b['d'] for b in record['bars']]
        if len(dates) != len(set(dates)):
            raise ValueError('Duplicate cached bar dates')
        bars[path.stem] = record
    rebuilt = []
    early_brackets, unfinished, missing_bars, changed_completed_returns = 0, 0, 0, 0
    for original in rows:
        row = {field: original.get(field, '') for field in dataset.COLUMNS}
        record = bars.get(row['symbol'])
        if row['valid']=='1' and record and row['session'] in cal.index:
            symbol_bars = {b['d']:b for b in record['bars']}
            observed_at = record.get('fetched_at')
            through = cal.completed_through(observed_at) if observed_at is not None else ''
            values = dataset.outcomes(symbol_bars, cal.sessions, cal.index[row['session']],
                                      float(row['entry_price']), row['in_session']=='1', through)
            row.update({k: '' if v is None else v for k,v in values.items()})
            row.update(cal.attest(row, symbol_bars, observed_at))
            if original['event_id'] in legacy_ids and not cal.accepts(row):
                horizon = cal.horizon(row['session'])
                if number(original['ret_5d']) is None: early_brackets += 1
                elif len(horizon)!=5 or horizon[-1]>through: unfinished += 1
                else: missing_bars += 1
            if cal.accepts(row) and number(original['ret_5d']) is not None:
                changed_completed_returns += abs(float(row['ret_5d'])-float(original['ret_5d'])) > .00011
        rebuilt.append(row)
    with tempfile.TemporaryDirectory(prefix='ponder-maturity-offline-') as directory:
        research=Path(directory)/'research';research.mkdir()
        (research/'calendar.json').write_text(json.dumps(payload))
        events=research/'events.csv'
        with events.open('w', newline='') as handle:
            writer=csv.DictWriter(handle,fieldnames=dataset.COLUMNS);writer.writeheader();writer.writerows(rebuilt)
        loaded=[r for r in promotion._load(str(events),calendar=cal) if r[3] in LIVE_LIKE]
        corrected=[r for r in rebuilt if r['family'] in LIVE_LIKE and cal.accepts(r)]
        assert loaded==[(r['ts_utc'],r['session'],r['symbol'],r['family'],float(r['bracket_5d'])) for r in corrected]
        evidence=Evidence(directory,directory,now_fn=lambda:as_of)
        recent=evidence.recent_check()
        assert recent and recent['events']==len(loaded)
        assert recent['holdout_mean']==legacy_summary(corrected)['holdout_mean_pct']
        candidate_entry_block = evidence.rules()['block']
        accepted_ids={r['event_id'] for r in corrected}
        assert all(len(cal.horizon(r['session']))==5 and r['horizon_end']<=cal.completed_through(float(r['outcome_observed_at'])) for r in corrected)
    sources = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (candidate/'ponder_live').glob('*.py')}
    return dict(schema=1, snapshot=metadata['captured_utc'], as_of=as_of,
        independent_calendar=dict(source='alpaca-calendar', digest=cal.digest, completed_through=cal.completed_through()),
        calendar_file_sha256=hashlib.sha256(Path(calendar_path).read_bytes()).hexdigest(),
        legacy=legacy_summary(legacy), corrected=legacy_summary(corrected),
        fixed_original_boundary=legacy_summary(corrected,boundary),
        excluded_legacy=dict(early_bracket=early_brackets, unfinished_daily_horizon=unfinished, missing_or_invalid_prices=missing_bars),
        completed_ret5_recomputations_changed=changed_completed_returns,
        candidate_entry_block=candidate_entry_block,
        producer_consumer_consistent=True, accepted_events=len(accepted_ids), candidate_source_hashes=sources,
        deployment='review only; live sources, settings and processes untouched',
        limitations=['Daily proxy is not an exact live replay; signal-day paths and five-session exit mismatch remain.',
                     'Existing split/statistics are retained to isolate maturity; overlap and strategy-parity work remain.',
                     'Calendar says when a bar can be complete; it does not attest provider price correctness or eliminate later revisions.'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot');parser.add_argument('--calendar',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args()
    result=validate(args.snapshot,args.calendar)
    destination=Path(args.output)
    with os.fdopen(os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600),'w') as handle:
        json.dump(result,handle,indent=2,allow_nan=False)
    destination.chmod(0o600)
    print(json.dumps({k:v for k,v in result.items() if k!='candidate_source_hashes'},indent=2))
