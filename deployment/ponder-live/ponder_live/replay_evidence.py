"""Session-aware reconstructed evidence, explicitly separate from live finality.

Historical publication vintages do not exist in this dataset. We assume availability
after the fifth exchange close plus the fixed publication buffer, never earlier.
Frozen adjusted prices may include later revisions; this is a retrospective proxy.
No historical observation timestamp or live maturity attestation is manufactured.
"""
from collections import defaultdict, OrderedDict
from copy import deepcopy
from .evidence import Evidence, LIVE_LIKE, summarize_families
from .maturity import FIELDS, MaturityError, PUBLICATION_BUFFER
from .promotion import evaluate_family
from .util import parse_ts


METHOD = dict(schema=2, kind='retrospective_daily_proxy', session_aware=True, exact_live_replay=False,
    fractional_execution_verified=False,
    availability='Assumed fifth exchange close + 2 hours, evaluated before the decision session opens.',
    historical_publication_vintages_verified=False,
    limitations=['Frozen adjusted prices can contain subsequent revisions and corporate-action information.',
                 'Historical entry scores, entry zones, quotes, actual intraday fills and historical regimes are unavailable.',
                 'Single-score selection, neutral regime, next-session daily exits and a five-session time exit are proxies.',
                 'Entries allocate before daily exits; exit proceeds are reusable next session, avoiding intraday exit-time assumptions.',
                 'Portfolio loss halts, market stress and broker/protection lifecycle checks are not modeled.',
                 'Simulated size ramp uses modeled closed trades; these are not actual account fills.',
                 'Gate counterfactual returns are descriptive and do not identify a causal benefit.'])


class ReconstructedEvidence(Evidence):
    def __init__(self, summary, recent, now):
        super().__init__('__offline_replay__', '__offline_replay__', now_fn=lambda:now)
        self.summary, self.recent_result = summary, recent
        # Cache compact decisions across scenario variants, not copies of every
        # underlying outcome pool for each historical session.
        self.assessments={symbol:Evidence.assess(self,symbol) for symbol in summary['by_symbol']}
        self.summary={**summary,'by_symbol':{}}

    def _load(self): return self.summary
    def recent_check(self): return self.recent_result
    def overrides(self): return {}
    def assess(self,symbol):
        return deepcopy(self.assessments[symbol]) if symbol in self.assessments else Evidence.assess(self,symbol)
    def regime(self):
        return dict(label='unknown historical regime', score=45.0,
                    note='Neutral assumption; historical regime publications unavailable')


class PIT:
    def __init__(self, rows, header, calendar=None):
        if calendar is None or not set(FIELDS).issubset(header):
            raise MaturityError('Session-aware replay requires a verified calendar and rebuilt event schema')
        self.calendar, self.indexed, self.cache = calendar, [], OrderedDict()
        for row in rows:
            try:
                stamp = parse_ts(row['ts_utc']).timestamp()
                horizon = calendar.horizon(row['session'])
                ready = calendar.records[horizon[-1]]['close'] + PUBLICATION_BUFFER if len(horizon)==5 and calendar.accepts(row) else float('inf')
                self.indexed.append((row, stamp, ready))
            except (KeyError, TypeError, ValueError):
                raise MaturityError('Invalid event chronology; reconstructed report withheld') from None

    def at(self, session):
        if session in self.cache:
            self.cache.move_to_end(session)
            return self.cache[session]
        if session not in self.calendar.records:
            raise MaturityError('Decision session missing from exchange calendar')
        opening = self.calendar.records[session]['open']
        fam = defaultdict(lambda:dict(events=0,valid=0,vals=[]))
        recent_rows = []
        for row, stamp, ready in self.indexed:
            if stamp >= opening or row['session'] >= session:
                continue
            family = fam[row['family']];family['events']+=1
            if row['valid']!='1':continue
            family['valid']+=1
            if ready >= opening:continue
            value=float(row['bracket_5d'])
            family['vals'].append((row['symbol'],value))
            if row['family'] in LIVE_LIKE:
                recent_rows.append((row['ts_utc'],row['session'],row['symbol'],row['family'],value))
        recent = evaluate_family(recent_rows) if len(recent_rows)>=100 else None
        result = ReconstructedEvidence(summarize_families(fam), recent, self.calendar.now)
        self.cache[session]=result
        if len(self.cache)>1024:self.cache.popitem(last=False)
        return result
