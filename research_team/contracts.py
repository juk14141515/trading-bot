"""Small offline regression/security checks runnable inside the stdlib worker."""
import ast
from datetime import datetime, timedelta
from pathlib import Path

from .inputs import numeric
from .statistics import independent_blocks, split


def run():
    from .sec_collector import PublicSEC, compare, xml_holdings
    checks=[]
    def check(name,function):
        try:
            assert function()
            checks.append({'check':name,'passed':True})
        except Exception as error:checks.append({'check':name,'passed':False,'error':type(error).__name__})
    def url_boundary():
        api=PublicSEC('Ponder offline QA qa@example.invalid')
        try:api.get('https://data.sec.gov.attacker.invalid/private')
        except ValueError:return api.requests==0
        return False
    def xml_boundary():
        try:xml_holdings(b'<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x/>')
        except ValueError:return True
        return False
    def code_boundary():
        forbidden={'eval','exec','submit_order','cancel_all_orders','close_all_positions','require_review'}
        for name in ('analysts.py','worker.py','queue.py','statistics.py','inputs.py'):
            tree=ast.parse(Path(__file__).with_name(name).read_text())
            for node in ast.walk(tree):
                if isinstance(node,ast.Call):
                    called=node.func.id if isinstance(node.func,ast.Name) else node.func.attr if isinstance(node.func,ast.Attribute) else ''
                    if called in forbidden:return False
                if isinstance(node,ast.Import) and any(n.name.split('.')[0] in ('requests','socket','subprocess') for n in node.names):return False
        return True
    rows=[{'session':(datetime(2025,1,1)+timedelta(days=i)).date().isoformat(),'net_pct':1,'symbol':'ABC'} for i in range(100)]
    check('nonfinite_outcomes_rejected',lambda:numeric('nan') is None and numeric('inf') is None)
    check('chronological_purge',lambda:len(split(rows)[0])==55 and len(split(rows)[1])==40)
    check('correlated_rows_not_independent',lambda:len(independent_blocks(rows*10))==20)
    check('SEC_host_boundary',url_boundary)
    check('XML_external_entity_boundary',xml_boundary)
    check('research_code_has_no_execution_calls',code_boundary)
    holding={'key':'A','issuer':'A','cusip':'123456789','shares':10,'reported_value':100}
    check('price_changes_not_mislabeled_as_purchases',lambda:not compare([dict(holding,reported_value=200)],[holding]))
    return checks
