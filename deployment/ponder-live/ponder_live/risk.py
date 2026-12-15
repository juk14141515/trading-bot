"""Equity-based loss limits that ignore deposits/withdrawals (cash flow with no trading activity)."""
import json, os
from decimal import Decimal as D
from .util import atomic_write_json


class RiskState:
    def __init__(self, path):
        self.path = path
        self.s = {}
        if os.path.exists(path):
            with open(path) as h:
                self.s = json.load(h)

    def update(self, equity, cash, position_sig, day):
        week = __import__('datetime').date.fromisoformat(day).strftime('%G-W%V')
        equity, cash = D(str(equity)), D(str(cash))
        s = self.s
        if not s:
            s.update(day=day, day_open=str(equity), high_water=str(equity), last_equity=str(equity),
                     last_cash=str(cash), last_sig=position_sig, flows='0', week=week, week_open=str(equity))
        else:
            d_cash = cash - D(s['last_cash'])
            d_eq = equity - D(s['last_equity'])
            if s['last_sig'] == position_sig and abs(d_cash) >= 1 and abs(d_eq - d_cash) <= 1:
                for k in ('day_open', 'high_water', 'week_open'):
                    s.setdefault('week_open', s['day_open'])
                    s[k] = str(D(s[k]) + d_cash)
                s['flows'] = str(D(s.get('flows', '0')) + d_cash)
            if s.get('week') != week:
                s['week'], s['week_open'] = week, str(equity)
            if s['day'] != day:
                s['day'], s['day_open'] = day, str(equity)
            if equity > D(s['high_water']):
                s['high_water'] = str(equity)
            s.update(last_equity=str(equity), last_cash=str(cash), last_sig=position_sig)
        atomic_write_json(self.path, s)
        return self.snapshot(equity)

    def snapshot(self, equity):
        s = self.s
        day_open, hw = D(s['day_open']), D(s['high_water'])
        wk = D(s.get('week_open', s['day_open']))
        return {'equity': equity, 'day_open': day_open, 'high_water': hw,
                'day_loss_pct': max(D(0), (day_open - equity) / day_open) if day_open > 0 else D(0),
                'drawdown_pct': max(D(0), (hw - equity) / hw) if hw > 0 else D(0),
                'week_loss_pct': max(D(0), (wk - equity) / wk) if wk > 0 else D(0)}
