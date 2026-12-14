"""Read-only rehearsal: prints every check and what the engine WOULD do. Places no orders."""
from decimal import Decimal as D
from .run import build
from .signals import load_candidates
from .config import LIMITS

eng = build()
snap = eng.snapshot()
for c in eng.checks(snap):
    print(('PASS ' if c['ok'] else 'FAIL ') + c['name'] + ' - ' + c['detail'])
print('control state:', eng.c.read()['state'], '-', eng.c.read().get('reason'))
try:
    cands = load_candidates(eng.signal_path, LIMITS)
    print('eligible signals:', [(x['symbol'], str(x['price'])) for x in cands[:5]])
except Exception as e:
    print('signals:', e)
print('market open:', snap['clock']['is_open'], '| window:', eng._entry_window(snap['clock']))
print('NO ORDERS PLACED')
