"""Research evidence gate.

Principle: research may TIGHTEN live decisions or re-rank candidates; it can never loosen a hard
limit in config.py. A dataset only counts as evidence after passing validity checks (enough matured
outcomes, not selection-biased). Datasets that fail are quarantined and shown, never silently used.
As outcomes mature and new data is written, validation is re-run automatically (mtime cache)."""
import csv, json, os, statistics, threading, time
from collections import defaultdict, deque
from decimal import Decimal as D
from .maturity import Calendar, MaturityError, FIELDS

LIVE_FILL_WEIGHT = 3.0                          # one real trade counts as three research events
RECENT_MIN_N, RECENT_BLOCK_T = 60, -2.5      # recent-holdout block for live-style signals
LIVE_LIKE = {'shadow_setups', 'near_miss_signals'}      # same candidate feed and exits the live engine uses: full weight
OTHER_WEIGHT = 0.5                                        # other validated setup families: supporting evidence
MIN_MATURED, MIN_MATURED_FRACTION, MAX_PLAUSIBLE_WIN = 30, 0.5, 0.90
MIN_SYMBOL_EVENTS, VETO_T, BOOST_T, MIN_STRATEGY_EVENTS = 15, -2.5, 2.5, 100
REGIME_BLOCK_BELOW, REGIME_BASE_AT, REGIME_BUMP = 35, 55, 4
METRIC = 'bracket_5d'


def _f(x):
    try:
        v = float(x)
        return v if v == v and abs(v) < 1000 else None
    except (TypeError, ValueError):
        return None


def wstats(pairs):
    """pairs: [(value, weight)] -> (effective n, weighted mean, t-stat of the mean vs 0). Conservative: events
    on consecutive days are not fully independent, so n is capped by the weights and the t-stat is shrunk 15%."""
    sw = sum(w for _, w in pairs)
    if sw < 2:
        return sw, 0.0, 0.0
    m = sum(v * w for v, w in pairs) / sw
    var = sum(w * (v - m) ** 2 for v, w in pairs) / max(sw - 1, 1)
    se = (var / sw) ** 0.5
    return sw, m, (m / se * 0.85) if se > 0 else 0.0


def summarize_families(fam, age_h=None):
    """Shared production/research aggregation; availability filtering belongs to the caller."""
    families, by_symbol, live_pool = [], defaultdict(list), []
    for name, f in sorted(fam.items()):
        m, vv = len(f['vals']), [v for _, v in f['vals']]
        wins = sum(v > 0 for v in vv) / m if m else 0
        status, reason = 'used', f'{m} completed five-session proxy events, win {wins*100:.0f}%, mean {sum(vv)/m:+.2f}%' if m else ''
        if name == 'live_fills' and m:
            status, reason = 'used', f'{m} real closed trades, mean {sum(vv)/m:+.2f}% after costs (weight x{LIVE_FILL_WEIGHT:g})'
        elif m < MIN_MATURED:
            status, reason = 'quarantined', f'only {m} matured outcomes (need {MIN_MATURED}); keeps collecting'
        elif f['valid'] and m / f['valid'] < MIN_MATURED_FRACTION:
            status, reason = 'quarantined', f'only {m/f["valid"]*100:.0f}% of valid events matured (selection risk)'
        elif wins > MAX_PLAUSIBLE_WIN:
            status, reason = 'quarantined', f'win rate {wins*100:.0f}% implausible: looks selection-biased'
        if status == 'used':
            w = LIVE_FILL_WEIGHT if name == 'live_fills' else 1.0 if name in LIVE_LIKE else OTHER_WEIGHT
            for sym, v in f['vals']:
                by_symbol[sym].append((v, w))
                if name in LIVE_LIKE or name == 'live_fills':
                    live_pool.append((v, w))
        families.append({'name': name, 'status': status, 'reason': reason, 'events': f['events'], 'matured': m})
    n, mean, t = wstats(live_pool)
    res = {'families': families, 'by_symbol': dict(by_symbol), 'missing': False,
           'strategy': {'n': int(n), 'mean': round(mean, 3), 't': round(t, 2)} if live_pool else None,
           'age_h': age_h}
    return res



class Evidence:
    def __init__(self, root, data_dir, now_fn=time.time):
        self.root, self.data_dir, self.now = root, data_dir, now_fn
        self.events_path = os.path.join(data_dir, 'research', 'events.csv')
        self._cache = None
        self._lock = threading.Lock()
        self.recent = deque(maxlen=25)

    # ----- curated events (written by ponder_live.dataset, refreshed by a timer; re-read when the file changes)
    def _load(self):
        try:
            st = os.stat(self.events_path)
        except OSError:
            return {'families': [], 'by_symbol': {}, 'strategy': None, 'age_h': None, 'missing': True}
        try:
            calendar = Calendar.load(os.path.join(self.data_dir, 'research', 'calendar.json'), self.now())
        except MaturityError:
            return {'families': [], 'by_symbol': {}, 'strategy': None, 'age_h': None,
                    'error': 'exchange-calendar finality unavailable; entries withheld'}
        lf = os.path.join(self.data_dir, 'research', 'live_fills.csv')
        try:
            lst = os.stat(lf)
            lkey = (lst.st_mtime, lst.st_size)
        except OSError:
            lkey = None
        key = (st.st_mtime_ns, st.st_size, lkey, calendar.digest, calendar.completed_through())
        if self._cache and self._cache[0] == key:
            return self._cache[1]
        fam = defaultdict(lambda: {'events': 0, 'valid': 0, 'vals': []})
        try:
            with open(self.events_path, newline='', encoding='utf-8') as h:
                reader = csv.DictReader(h)
                if not set(FIELDS).issubset(reader.fieldnames or []):
                    raise MaturityError('Legacy research rows require a calendar-verified rebuild')
                for r in reader:
                    f = fam[r['family']]
                    f['events'] += 1
                    if r.get('valid') != '1':
                        continue
                    f['valid'] += 1
                    v, r5 = _f(r.get(METRIC)), _f(r.get('ret_5d'))
                    if v is not None and r5 is not None and calendar.accepts(r):
                        f['vals'].append((r['symbol'], v))
            if lkey:                                   # the bot's own real trades: the strongest evidence there is
                with open(lf, newline='') as h:
                    for r in csv.DictReader(h):
                        v = _f(r.get('ret_pct'))
                        if v is not None and r.get('symbol'):
                            f = fam['live_fills']
                            f['events'] += 1; f['valid'] += 1
                            f['vals'].append((r['symbol'], v - 0.10))
        except Exception as e:
            return {'families': [], 'by_symbol': {}, 'strategy': None, 'age_h': None,
                    'error': str(e) if isinstance(e, MaturityError) else type(e).__name__}
        res = summarize_families(fam, round((self.now() - st.st_mtime) / 3600, 1))
        self._cache = (key, res)
        return res

    def datasets(self):
        with self._lock:
            d = self._load()
            out = list(d['families'])
            if d.get('error'):
                out.append({'name': 'research maturity', 'status': 'quarantined', 'reason': d['error']})
            if d.get('missing'):
                out = [{'name': 'curated events', 'status': 'missing', 'reason': 'data/research/events.csv not built yet'}]
            return out

    def strategy(self):
        with self._lock:
            return self._load().get('strategy')

    # ----- recent walk-forward check of the live-style signals (same test the promotion gate uses)
    def recent_check(self):
        from . import promotion
        if not os.path.exists(self.events_path):
            return None  # Preserve the existing explicit no-dataset policy.
        try:
            calendar = Calendar.load(os.path.join(self.data_dir, 'research', 'calendar.json'), self.now())
            st = os.stat(self.events_path)
            key = (st.st_mtime_ns, st.st_size, calendar.digest, calendar.completed_through())
            if getattr(self, '_rc', None) and self._rc[0] == key:
                return self._rc[1]
            rows = [r for r in promotion._load(self.events_path, calendar=calendar) if r[3] in LIVE_LIKE]
            res = promotion.evaluate_family(rows) if len(rows) >= 100 else None
            self._rc = (key, res)
            return res
        except Exception:
            return {'maturity_error': 'research finality unavailable; entries withheld'}

    # ----- regime
    def regime(self):
        path = os.path.join(self.root, 'static/research/market_regime_filter_latest.json')
        try:
            d = json.load(open(path))
            age = self.now() - os.stat(path).st_mtime
            score = float(d['regime_score'])
            if age > 6 * 3600 and self._market_hours_hint():
                return {'label': d.get('regime'), 'score': 45.0, 'note': 'regime file stale; treated as Neutral'}
            return {'label': d.get('regime'), 'score': score, 'note': ''}
        except Exception:
            return {'label': 'unknown', 'score': 45.0, 'note': 'regime unreadable; treated as Neutral'}

    def _market_hours_hint(self):
        t = time.gmtime(self.now())
        return t.tm_wday < 5 and 13 <= t.tm_hour < 22

    def rules(self):
        reg = self.regime()
        s = reg['score']
        with self._lock:
            evidence = self._load()
        st = evidence.get('strategy')
        if evidence.get('error'):
            return {'block': evidence['error'], 'bump': 0, 'regime': reg}
        if s < REGIME_BLOCK_BELOW:
            return {'block': f"risk-off regime ({reg['label']} {s:.0f})", 'bump': 0, 'regime': reg}
        if st and st['n'] >= MIN_STRATEGY_EVENTS and st['t'] <= VETO_T:
            return {'block': f"validated evidence: live-style signals lose money net of costs (n={st['n']}, mean {st['mean']:+.2f}%, t={st['t']})",
                    'bump': 0, 'regime': reg}
        rc = self.recent_check()
        if rc and rc.get('maturity_error'):
            return {'block': rc['maturity_error'], 'bump': 0, 'regime': reg}
        if rc and rc['holdout_events'] >= RECENT_MIN_N and rc['holdout_t_by_session'] <= RECENT_BLOCK_T and (rc['holdout_mean'] or 0) < 0:
            return {'block': f"recent evidence: live-style signals are losing in the latest 40% of history (n={rc['holdout_events']}, mean {rc['holdout_mean']:+.2f}%, t={rc['holdout_t_by_session']}); entries resume when this recovers",
                    'bump': 0, 'regime': reg}
        return {'block': None, 'bump': 0 if s >= REGIME_BASE_AT else REGIME_BUMP, 'regime': reg}

    def overrides(self):
        try:
            return json.load(open(os.path.join(self.data_dir, 'research_overrides.json'))).get('block', {})
        except Exception:
            return {}

    # ----- per candidate
    def assess(self, symbol):
        out = {'symbol': symbol, 'veto': None, 'rank_adj': 0.0, 'notes': []}
        blocked = self.overrides()
        if symbol in blocked:
            out['veto'] = f'operator research block: {blocked[symbol]}'
            return out
        with self._lock:
            pool = self._load()['by_symbol'].get(symbol, [])
        n, mean, t = wstats(pool)
        if n < MIN_SYMBOL_EVENTS:
            out['notes'].append(f'no validated evidence for {symbol} ({n:.0f} events); neutral')
            return out
        win = sum(w for v, w in pool if v > 0) / n
        out.update(n=round(n, 1), mean=round(mean, 3), win=round(win, 3), t=round(t, 2))
        if t <= VETO_T and mean < -0.5:
            out['veto'] = f'validated evidence negative (n={n:.0f}, mean {mean:+.2f}%, win {win*100:.0f}%, t={t:.1f})'
        else:
            adj = 0.0
            if t >= BOOST_T and mean > 0.5:
                adj = min(2.0, mean * 0.5)
            elif mean < 0 and t < -1.0:
                adj = max(-4.0, mean * 1.0)
            out['rank_adj'] = adj
            out['notes'].append(f'validated evidence n={n:.0f}, mean {mean:+.2f}%, t={t:.1f}')
        return out

    def log(self, rec):
        rec = dict(rec, at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self.now())))
        self.recent.appendleft(rec)
        try:
            p = os.path.join(self.data_dir, 'research_decisions.jsonl')
            if os.path.exists(p) and os.path.getsize(p) > 2_000_000:
                os.replace(p, p + '.1')
            with open(p, 'a') as h:
                h.write(json.dumps(rec, default=str) + '\n')
        except OSError:
            pass

    def summary(self):
        r = self.rules()
        return {'regime': r['regime'], 'block': r['block'], 'bump': r['bump'],
                'datasets': [{k: d.get(k) for k in ('name', 'status', 'reason')} for d in self.datasets()],
                'strategy': self.strategy(), 'data_age_h': self._load().get('age_h'),
                'recent': list(self.recent)[:10]}
