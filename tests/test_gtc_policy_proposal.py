"""Regress native future-entry GTC brackets with a fake broker only."""
import importlib.util,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'deployment/ponder-live'));sys.path.insert(0,str(ROOT/'deployment/ponder-live/tests'))
from test_live import Fake,NOW,feed
from ponder_live.control import Control
from ponder_live.intents import Intents
from ponder_live.risk import RiskState

class GTCProposal(unittest.TestCase):
    def test_future_native_bracket_uses_gtc_with_prices_and_risk_unchanged(self):
        live=(ROOT/'deployment/ponder-live/ponder_live/engine.py').read_text();before="'time_in_force': 'gtc', 'order_class': 'bracket'"
        self.assertEqual(live.count(before),1)
        proposed=live.replace(before,"'time_in_force': 'gtc', 'order_class': 'bracket'")
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'candidate.py';path.write_text(proposed)
            spec=importlib.util.spec_from_file_location('ponder_live._gtc_candidate',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            broker=Fake();control=Control(root/'control.json');intents=Intents(str(root/'intents.sqlite3'));self.addCleanup(intents.db.close)
            signal=root/'signals.json';feed(str(signal))
            engine=module.Engine(broker,control,intents,RiskState(str(root/'risk.json')),str(signal),now_fn=lambda:NOW)
            engine.start();plan={'symbol':'ABC','qty':1,'price':10,'stop':9.4,'take':11.2,'planned_loss':.6}
            engine._submit(plan)
            order=broker.submitted[0];self.assertEqual(order['time_in_force'],'gtc');self.assertEqual(order['order_class'],'bracket')
            self.assertEqual(order['qty'],'1');self.assertEqual(order['stop_loss']['stop_price'],'9.4');self.assertEqual(order['take_profit']['limit_price'],'11.2')
        # Activated source uses persistent native brackets; existing broker orders are separate.
        self.assertIn(before,(ROOT/'deployment/ponder-live/ponder_live/engine.py').read_text())
