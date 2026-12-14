"""Recover broker IDs after a lost submit response using GET of original IDs.

No submits, cancellations or releases. A verified existing response updates the
original durable reservation, allowing native children to be monitored.
"""
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
from order_intents import _validate, _record


def bind_observed(api, root):
    path = Path(root)/'order_intents.sqlite3'
    result = {'checked':0,'bound':0,'entry_hold':False}
    try:
        if not path.exists():
            return result
        if path.is_symlink():
            raise ValueError()
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as conn:
            conn.row_factory=sqlite3.Row
            rows=[dict(row) for row in conn.execute('SELECT * FROM order_intents WHERE released=0 AND broker_order_id IS NULL LIMIT 11')]
        if len(rows)>10:
            result['entry_hold']=True
        for row in rows[:10]:
            result['checked']+=1
            try:
                order=api.get_order_by_client_order_id(row['client_order_id'])
                broker_id,status=_validate(order,row)
                fields=json.loads(row['request_json'])
                if 'qty' in fields:
                    expected,actual=Decimal(str(fields['qty'])),Decimal(str(order.qty))
                    if not expected.is_finite() or actual!=expected:
                        raise ValueError()
                if fields.get('order_class','simple') != getattr(order,'order_class','simple'):
                    raise ValueError()
                _record(path,row,status,broker_id)
                result['bound']+=1
            except Exception:
                result['entry_hold']=True
        return result
    except Exception:
        result['entry_hold']=True
        return result
