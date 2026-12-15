"""Strategy connection: reads the existing Ponder scanner output (top_10_candidates_v2.json).
Read-only; this file can never create an order by itself."""
import json, os, time
from decimal import Decimal as D


def load_candidates(path, limits, now_epoch=None):
    now_epoch = now_epoch or time.time()
    st = os.stat(path)
    age = now_epoch - st.st_mtime
    if age > limits['signal_max_age_s'] or age < -5:
        raise ValueError(f'scanner output stale ({int(age)}s old)')
    with open(path) as h:
        rows = json.load(h)
    out = []
    for r in rows:
        try:
            sym = r['symbol']
            if sym != sym.strip().upper() or not sym.isalpha() or len(sym) > 5:
                continue
            zone = str(r.get('entry_zone', ''))
            if 'Entry Zone' not in zone:
                continue
            if r['final_score'] < limits['min_final_score'] or r['entry_score'] < limits['min_entry_score']:
                continue
            price = D(str(r['price']))
            if price <= 0:
                continue
            out.append({'symbol': sym, 'price': price, 'score': r['final_score'], 'entry_score': r['entry_score']})
        except (KeyError, TypeError, ValueError, ArithmeticError):
            continue
    out.sort(key=lambda c: (-c['score'], -c['entry_score']))
    return out
