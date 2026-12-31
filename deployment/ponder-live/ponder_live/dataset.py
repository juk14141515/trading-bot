"""Research data curation: turns every raw research file into one validated, outcome-filled event table.

Raw files (shadow setups, near misses, historical setups, intraday shadow signals) are append-only logs
written by other services; they are never modified. This module reads them, drops nothing silently
(every rejected row is counted with a reason), recomputes a daily-bar proxy
(6% stop / 12% target, five-session time exit, assumed cost), de-duplicates to one
event per symbol-session, and writes data/research/events.csv + manifest.json.
It is idempotent and safe to run any time; new files and new rows are picked up automatically."""
import csv, glob, json, os, re, sys, time
from .maturity import Calendar, MaturityError, FIELDS, finite, valid_bar, iso_date
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
STOP_PCT, TARGET_PCT, COST_PCT = 6.0, 12.0, 0.10      # live exit rules + assumed round-trip friction
HORIZONS = (1, 3, 5)
PRIORITY = {'shadow_setups': 0, 'near_miss_signals': 1}   # lower = preferred when the same symbol-session repeats
SKIP_FILES = {'crypto_setups.csv'}                         # equities-only account
ALIASES = {'ts': ('timestamp', 'time', 'created_at', 'signal_time'), 'symbol': ('symbol', 'ticker'),
           'score': ('score', 'final_score', 'entry_score'), 'price': ('entry_price', 'entry_reference_price', 'price'),
           'regime': ('market_regime', 'regime')}
COLUMNS = ['event_id', 'family', 'symbol', 'session', 'ts_utc', 'in_session', 'score', 'regime', 'entry_price', 'base_close',
           'valid', 'reject_reason', 'ret_1d', 'ret_3d', 'ret_5d', 'bracket_5d', 'bracket_exit', 'bracket_1d', 'returns_source'] + FIELDS
_SYM = re.compile(r'^[A-Z]{1,5}(\.[A-Z])?$')


def _f(x):
    try:
        v = float(x)
        return v if finite(v) is not None else None
    except (TypeError, ValueError):
        return None


def parse_ts(s):
    """-> (aware UTC datetime, date_only). Naive timestamps are treated as dates (close-of-day entries)."""
    s = str(s or '').strip()
    if not s:
        return None, False
    try:
        d = datetime.fromisoformat(s.replace('Z', '+00:00'))
    except ValueError:
        return None, False
    date_only = d.tzinfo is None and d.hour == 0 and d.minute == 0 and d.second == 0
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc), date_only


# ---------------------------------------------------------------- bars
class Bars:
    """Daily bars per symbol, cached on disk, fetched from the Alpaca market-data API (read only)."""

    def __init__(self, cache_dir, key=None, secret=None, fetch=None, now_fn=time.time):
        self.dir, self.key, self.secret, self.now = cache_dir, key, secret, now_fn
        self._fetch = fetch or self._http_fetch
        os.makedirs(cache_dir, exist_ok=True)
        self.data, self.errors, self.observed_at = {}, [], {}

    def _path(self, sym):
        return os.path.join(self.dir, sym.replace('/', '_') + '.json')

    def _http_fetch(self, syms, start, end):
        import urllib.request, urllib.parse
        out, token = {s: [] for s in syms}, None
        for _ in range(60):
            q = {'symbols': ','.join(syms), 'timeframe': '1Day', 'start': start, 'end': end, 'limit': 10000,
                 'adjustment': 'split', 'feed': 'sip'}
            if token:
                q['page_token'] = token
            req = urllib.request.Request('https://data.alpaca.markets/v2/stocks/bars?' + urllib.parse.urlencode(q),
                                         headers={'APCA-API-KEY-ID': self.key, 'APCA-API-SECRET-KEY': self.secret})
            try:
                d = json.load(urllib.request.urlopen(req, timeout=30))
            except Exception:
                q['feed'] = 'iex'
                req = urllib.request.Request('https://data.alpaca.markets/v2/stocks/bars?' + urllib.parse.urlencode(q),
                                             headers={'APCA-API-KEY-ID': self.key, 'APCA-API-SECRET-KEY': self.secret})
                d = json.load(urllib.request.urlopen(req, timeout=30))
            for s, bars in (d.get('bars') or {}).items():
                out.setdefault(s, []).extend(bars)
            token = d.get('next_page_token')
            if not token:
                break
        return out

    def load(self, symbols, start, end):
        """Make sure every symbol has bars covering [start, end]; returns nothing, fills self.data."""
        today = datetime.fromtimestamp(self.now(), timezone.utc).date().isoformat()
        need = []
        for s in sorted(set(symbols)):
            rec = None
            try:
                rec = json.load(open(self._path(s)))
                dates = [iso_date(bar['d']) for bar in rec['bars']]
                observed = finite(rec.get('fetched_at'))
                if (not dates or dates != sorted(set(dates)) or observed is None
                        or observed > self.now() + 1 or not all(valid_bar(bar) for bar in rec['bars'])):
                    raise ValueError('invalid cached bars')
                iso_date(rec['start'])
            except (KeyError, TypeError, ValueError):
                rec = None
                self.errors.append('invalid cached bars for ' + s + '; withheld')
            except Exception:
                pass
            fresh = bool(rec) and rec['start'] <= start and self.now() - rec.get('fetched_at', 0) < 3 * 3600
            self.data[s] = {b['d']: b for b in rec['bars']} if rec else {}
            self.observed_at[s] = rec.get('fetched_at') if rec else None
            if not fresh:
                need.append(s)
        for i in range(0, len(need), 40):
            chunk = need[i:i + 40]
            try:
                got = self._fetch(chunk, start, end)
            except Exception as e:
                self.errors.append(f'fetch failed for {len(chunk)} symbols: {type(e).__name__}')
                continue
            for s in chunk:
                try:
                    bars = [{'d': iso_date(b['t'][:10]), 'o': b['o'], 'h': b['h'], 'l': b['l'], 'c': b['c']} for b in got.get(s, [])]
                except (KeyError, TypeError, ValueError, AttributeError):
                    self.errors.append('malformed fetched bars for ' + s + '; withheld')
                    continue
                if not bars:
                    continue
                dates = [bar['d'] for bar in bars]
                if dates != sorted(set(dates)) or not all(valid_bar(bar) for bar in bars):
                    self.errors.append('invalid fetched bars for ' + s + '; withheld')
                    continue
                self.data[s] = {b['d']: b for b in bars}
                self.observed_at[s] = self.now()
                tmp = self._path(s) + '.tmp'
                json.dump({'start': start, 'end': end, 'fetched': today, 'fetched_at': self.now(), 'bars': bars}, open(tmp, 'w'))
                os.replace(tmp, self._path(s))


# ---------------------------------------------------------------- outcome math
def sessions_from(bars_spy):
    return sorted(bars_spy)


def base_session(sessions, ts_utc):
    """Latest session that had opened by ts_utc -> (index, in_session)."""
    et = ts_utc.astimezone(ET)
    d = et.date().isoformat()
    i = bisect_right(sessions, d) - 1            # last session date <= signal date
    if i < 0:
        return None, False
    in_s = sessions[i] == d and (9 * 60 + 30) <= et.hour * 60 + et.minute < 16 * 60
    if sessions[i] == d and et.hour * 60 + et.minute < 9 * 60 + 30:
        i -= 1                                    # pre-market: last completed session is the previous one
        if i < 0:
            return None, False
    return i, in_s


def outcomes(bars, sessions, i, entry, in_session, last_known):
    """Forward returns (%, net of cost) and bracket result using sessions after the base session."""
    out = {'ret_1d': None, 'ret_3d': None, 'ret_5d': None, 'bracket_5d': None, 'bracket_exit': '', 'bracket_1d': None}
    stop, tgt = entry * (1 - STOP_PCT / 100), entry * (1 + TARGET_PCT / 100)
    state, pnl = None, None
    for n in range(1, max(HORIZONS) + 1):
        j = i + n
        if j >= len(sessions) or sessions[j] > last_known:
            break
        b = bars.get(sessions[j])
        if not valid_bar(b):
            break
        if n in HORIZONS:
            out[f'ret_{n}d'] = round((b['c'] / entry - 1) * 100 - COST_PCT, 4)
        if state is None:
            if b['o'] <= stop:
                state, pnl = 'stop', (b['o'] / entry - 1) * 100
            elif b['o'] >= tgt:
                state, pnl = 'target', (b['o'] / entry - 1) * 100
            elif b['l'] <= stop:
                state, pnl = 'stop', -STOP_PCT                   # both touched after open: stop first
            elif b['h'] >= tgt:
                state, pnl = 'target', TARGET_PCT
            if state:
                out['bracket_exit'] = state
                out['bracket_5d'] = round(pnl - COST_PCT, 4)
                if n == 1:
                    out['bracket_1d'] = out['bracket_5d']
            elif n == 1:
                out['bracket_1d'] = round((b['c'] / entry - 1) * 100 - COST_PCT, 4)
        if n == 1 and state and out['bracket_1d'] is None:
            out['bracket_1d'] = out['bracket_5d']
    if state is None and out['ret_5d'] is not None:
        out['bracket_5d'], out['bracket_exit'] = out['ret_5d'], 'time5'
    elif state is not None:
        out['bracket_exit'] = state
    if state and out['bracket_1d'] is None:
        out['bracket_1d'] = out['bracket_5d']
    return out


# ---------------------------------------------------------------- readers
def _pick(row, key):
    for a in ALIASES[key]:
        if a in row and row[a] not in (None, ''):
            return row[a]
    return None


def read_rows(path):
    """Yield dicts from .csv or .jsonl; returns (rows, error)."""
    try:
        if path.endswith('.jsonl'):
            rows = []
            for line in open(path, encoding='utf-8'):
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
            return rows, None
        with open(path, newline='', encoding='utf-8') as h:
            return list(csv.DictReader(h)), None
    except Exception as e:
        return [], f'unreadable: {type(e).__name__}'


def discover(root):
    files = []
    rd = os.path.join(root, 'research_data')
    for p in sorted(glob.glob(os.path.join(rd, '*.csv'))):
        n = os.path.basename(p)
        if n in SKIP_FILES:
            continue
        if n.endswith('_setups.csv') or n in ('near_miss_signals.csv',):
            files.append((n[:-4], p))
    return files


def build(root, out_dir, key, secret, bars=None, now_fn=time.time, calendar=None):
    os.makedirs(out_dir, exist_ok=True)
    manifest = {'built_at': datetime.fromtimestamp(now_fn(), timezone.utc).isoformat(timespec='seconds'),
                'assumptions': {'stop_pct': STOP_PCT, 'target_pct': TARGET_PCT, 'cost_pct': COST_PCT,
                                'metric': 'bracket_5d = daily 6%/12% proxy within 5 completed sessions, else 5-session close, net of assumed cost; not exact live exits'},
                'sources': {}, 'warnings': []}
    try:
        calendar = calendar or Calendar.load(os.path.join(out_dir, 'calendar.json'), now_fn())
        manifest['maturity'] = dict(schema=1, status='verified_calendar', calendar_digest=calendar.digest,
                                    completed_through=calendar.completed_through(), publication_buffer_seconds=7200)
    except MaturityError as error:
        calendar = None
        manifest['maturity'] = dict(schema=1, status='unavailable', reason=str(error))
        manifest['warnings'].append('Exchange-calendar finality unavailable: evidence withheld')
    raw = []   # (family, row-dict normalised)
    for fam, path in discover(root):
        rows, err = read_rows(path)
        info = {'rows': len(rows), 'unusable': {}}
        manifest['sources'][fam] = info
        if err:
            info['error'] = err
            continue
        if rows and not (any(a in rows[0] for a in ALIASES['ts']) and any(a in rows[0] for a in ALIASES['symbol'])):
            info['error'] = 'unrecognised schema (no timestamp/symbol columns); not used'
            manifest['warnings'].append(f'{fam}: unrecognised schema')
            continue
        for r in rows:
            sym, price = (_pick(r, 'symbol') or '').strip().upper(), _f(_pick(r, 'price'))
            ts, date_only = parse_ts(_pick(r, 'ts'))
            why = None
            if not _SYM.match(sym):
                why = 'not an equity symbol'
            elif ts is None:
                why = 'bad timestamp'
            elif ts.timestamp() > now_fn() + 1:
                why = 'future timestamp'
            elif not price or price <= 0:
                why = 'missing entry price'
            if why:
                info['unusable'][why] = info['unusable'].get(why, 0) + 1
                continue
            raw.append((fam, {'symbol': sym, 'ts': ts, 'date_only': date_only, 'score': _f(_pick(r, 'score')),
                              'regime': _pick(r, 'regime') or '', 'price': price,
                              'prov': {h: _f(r.get(f'next_{h}d_return')) for h in HORIZONS}}))
    if not raw:
        _write(out_dir, [], manifest)
        return manifest
    syms = {r['symbol'] for _, r in raw} | {'SPY'}
    first = min(r['ts'] for _, r in raw).date() - timedelta(days=7)
    start, end = first.isoformat(), datetime.fromtimestamp(now_fn(), timezone.utc).date().isoformat()
    b = bars or Bars(os.path.join(out_dir, 'bars'), key, secret, now_fn=now_fn)
    b.load(syms, start, end)
    # A real data fetch can finish after the calendar's construction clock. Revalidate
    # against trusted wall time after collection, never against timestamps in the cache.
    # Each outcome still uses its original price observation time and full buffer.
    if calendar is not None:
        try:
            calendar = Calendar(dict(schema=1, source='alpaca-calendar', fetched_at=calendar.fetched_at,
                                     start=calendar.start, end=calendar.end,
                                     sessions=list(calendar.records.values())), now_fn())
            manifest['maturity'].update(completed_through=calendar.completed_through())
        except MaturityError as error:
            calendar = None
            manifest['maturity'] = dict(schema=1, status='unavailable', reason=str(error))
            manifest['warnings'].append('Exchange-calendar finality expired during collection: evidence withheld')
    manifest['warnings'] += b.errors
    sessions = calendar.sessions if calendar else []
    # One event per symbol-session; overlapping horizons remain dependent.
    best = {}
    for fam, r in raw:
        if sessions:
            i, in_s = base_session(sessions, r['ts'])
            if r['date_only'] and i is not None:
                i, in_s = bisect_right(sessions, r['ts'].date().isoformat()) - 1, False
        else:
            i, in_s = None, False
        sess = sessions[i] if i is not None else r['ts'].date().isoformat()
        k = (r['symbol'], sess)
        rank = (0 if in_s else 1, PRIORITY.get(fam, 9), r['ts'])
        if k not in best or rank < best[k][0]:
            best[k] = (rank, fam, r, i, in_s)
    events, stats = [], {}
    for (sym, sess), (_, fam, r, i, in_s) in sorted(best.items(), key=lambda kv: kv[1][2]['ts']):
        st = stats.setdefault(fam, {'events': 0, 'valid': 0, 'rejected': {}, 'matured_5d': 0, 'wins_5d': 0})
        st['events'] += 1
        bars_s = b.data.get(sym, {})
        ev = {c: '' for c in COLUMNS}
        ev.update(event_id=f'{sym}-{sess}', family=fam, symbol=sym, session=sess, ts_utc=r['ts'].isoformat(timespec='seconds'),
                  in_session=int(in_s), score=r['score'] if r['score'] is not None else '', regime=r['regime'],
                  entry_price=r['price'], valid=0, returns_source='bars')
        why = None
        if i is None or not bars_s or sess not in bars_s:
            why = 'no price bars for symbol/session'
        else:
            bb = bars_s[sess]
            ev['base_close'] = bb.get('c', '')
            if not valid_bar(bb):
                why = 'invalid base price bar'
            elif in_s and not (bb['l'] * 0.99 <= r['price'] <= bb['h'] * 1.01):
                why = 'entry price outside that session\'s range'
            elif not in_s and abs(r['price'] / bb['c'] - 1) > 0.015:
                why = 'entry price far from last close'
        if why:
            ev['reject_reason'] = why
            st['rejected'][why] = st['rejected'].get(why, 0) + 1
            events.append(ev)
            continue
        observed_at = getattr(b, 'observed_at', {}).get(sym)
        last_known = calendar.completed_through(observed_at) if observed_at is not None else ''
        o = outcomes(bars_s, sessions, i, r['price'], in_s, last_known)
        ev.update({k2: ('' if v is None else v) for k2, v in o.items()})
        ev['valid'] = 1
        ev.update(calendar.attest(ev, bars_s, observed_at))
        st['valid'] += 1
        if calendar.accepts(ev):
            st['matured_5d'] += 1
            st['wins_5d'] += o['bracket_5d'] > 0
        events.append(ev)
    for fam, st in stats.items():
        st['win_rate_5d'] = round(st['wins_5d'] / st['matured_5d'], 3) if st['matured_5d'] else None
        manifest['sources'][fam].update(st)
    for fam, info in manifest['sources'].items():
        if 'error' not in info and 'events' not in info and info['rows']:
            info['note'] = 'every usable row duplicates a symbol-session already counted from another source'
    manifest['analysis_started_at'] = manifest['built_at']
    manifest['built_at'] = datetime.fromtimestamp(now_fn(), timezone.utc).isoformat(timespec='seconds')
    manifest['events_total'] = len(events)
    manifest['events_valid'] = sum(e['valid'] for e in events)
    manifest['events_matured'] = sum(1 for e in events if calendar and calendar.accepts(e))
    _write(out_dir, events, manifest)
    return manifest


def _write(out_dir, events, manifest):
    tmp = os.path.join(out_dir, 'events.csv.tmp')
    with open(tmp, 'w', newline='') as h:
        w = csv.DictWriter(h, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(events)
    os.replace(tmp, os.path.join(out_dir, 'events.csv'))
    tmp = os.path.join(out_dir, 'manifest.json.tmp')
    json.dump(manifest, open(tmp, 'w'), indent=1)
    os.replace(tmp, os.path.join(out_dir, 'manifest.json'))


def main():
    root = os.environ.get('PONDER_ROOT', '/home/ubuntu/trading-bot')
    out = os.environ.get('PONDER_RESEARCH_OUT', '/home/ubuntu/ponder-live/data/research')
    from .maturity_calendar import refresh
    os.makedirs(out, exist_ok=True)
    try:
        refresh(os.path.join(out, 'calendar.json'), os.environ.get('APCA_API_KEY_ID'),
                os.environ.get('APCA_API_SECRET_KEY'), time.time())
    except MaturityError:
        # A still-fresh previous calendar may be used; expired/missing calendars
        # produce an explicit unavailable manifest and no accepted evidence.
        pass
    m = build(root, out, os.environ.get('APCA_API_KEY_ID'), os.environ.get('APCA_API_SECRET_KEY'))
    print(json.dumps({k: m[k] for k in m if k != 'sources'}, indent=1))
    for fam, s in m['sources'].items():
        print(fam, {k: v for k, v in s.items() if k != 'unusable'}, s.get('unusable') or '')
    return 0


if __name__ == '__main__':
    sys.exit(main())
