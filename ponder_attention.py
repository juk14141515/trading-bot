"""Research follow-up acknowledgements, independent of live trading or critical calls."""
import hashlib
import json
from pathlib import Path
from ponder_team_brief import brief

PATH=Path('/srv/ponder-conversation/attention.json')


def signature(report,now=None):
    actions=[row for row in brief(report,now).get('actions',[]) if row.get('category') in ('engine','account','security')]
    rows=[(row['id'],row['why'],row['next_step']) for row in actions]
    security=next((row for row in report.get('roles',[]) if row.get('id')=='security_analyst'),{})
    if security and actions:rows.append(('security_findings',security.get('findings',[])))
    return hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest() if rows else None


def receipt(path=PATH):
    try:
        with path.open('rb') as handle:raw=handle.read(4097)
        if len(raw)>4096:return {}
        value=json.loads(raw)
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}
