import copy,tempfile,unittest
from pathlib import Path
from decimal import Decimal as D
from test_live import Fake, NOW, feed
from ponder_live.broker import LiveBroker,BrokerError
from ponder_live.control import Control,REVIEW
from ponder_live.engine import Engine
from ponder_live.intents import Intents
from ponder_live.risk import RiskState

PARENT='11111111-1111-4111-8111-111111111111'

class LinkedBracket(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);root=Path(self.tmp.name)
        self.b=Fake();self.c=Control(root/'control.json');self.i=Intents(str(root/'intents.db'));self.addCleanup(self.i.db.close)
        feed(str(root/'signals.json'))
        self.e=Engine(self.b,self.c,self.i,RiskState(str(root/'risk.json')),str(root/'signals.json'),now_fn=lambda:NOW)
        self.b.pos=[dict(symbol='ABC',qty='11',qty_available='0',avg_entry_price='5.4485',current_price='5.50',market_value='60.5',unrealized_pl='.56')]
        self.target=dict(id='target',symbol='ABC',side='sell',type='limit',qty='11',filled_qty='0',status='new',order_class='bracket',client_order_id='broker-target',limit_price='6.10')
        self.stop=dict(id='stop',symbol='ABC',side='sell',type='stop',qty='11',filled_qty='0',status='held',order_class='bracket',client_order_id='broker-stop',stop_price='5.12')
        self.parent=dict(id=PARENT,symbol='ABC',side='buy',qty='11',filled_qty='11',order_class='bracket',status='filled',legs=[self.target,self.stop])
        self.b.orders=[copy.deepcopy(self.target)];self.b.order_by_id=lambda identity:copy.deepcopy(self.parent)
        self.i.create('pl-entry','ABC',11);self.i.update('pl-entry','FILLED',PARENT)
        self.c.require_review('existing review retained')
    def test_held_stop_recognized_and_target_owned_without_extra_sell(self):
        snap=self.e.snapshot();self.assertEqual(self.e.coverage('ABC',snap['orders']),D(11))
        checks={r['name']:r['ok'] for r in self.e.checks(snap)}
        self.assertTrue(checks['Every position has exact stop protection']);self.assertTrue(checks['All open orders recognised'])
        self.assertEqual(self.e.protect(snap),[]);self.assertEqual(self.b.submitted,[])
        self.assertEqual(self.c.state,REVIEW)
    def test_same_stop_in_two_responses_is_counted_once(self):
        self.b.orders.append(copy.deepcopy(self.stop));snap=self.e.snapshot()
        self.assertEqual(self.e.coverage('ABC',snap['orders']),11)
        self.assertEqual(len(snap['orders']),2)
    def test_terminal_stops_never_supply_coverage(self):
        for status in ['canceled','expired','rejected','filled','replaced','done_for_day','pending_cancel']:
            self.parent['legs'][1]['status']=status
            snap=self.e.snapshot();self.assertEqual(self.e.coverage('ABC',snap['orders']),0)
            self.e.protect(snap)
        self.assertEqual(self.b.submitted,[])
    def test_unfilled_parent_does_not_activate_held_stop(self):
        self.parent.update(status='partially_filled',filled_qty='2')
        self.assertEqual(self.e.coverage('ABC',self.e.snapshot()['orders']),0)
    def test_unlinked_or_mismatched_parent_does_not_grant_ownership(self):
        for key,value in [('id','other'),('symbol','ZZZ'),('side','sell')]:
            old=self.parent[key];self.parent[key]=value;snap=self.e.snapshot()
            self.assertFalse(next(r['ok'] for r in self.e.checks(snap) if r['name']=='All open orders recognised'))
            self.assertEqual(self.e.coverage('ABC',snap['orders']),0);self.parent[key]=old
    def test_reserved_shares_do_not_trigger_rejected_sell_loop(self):
        self.parent['legs']=[]
        for _ in range(3):self.e.protect(self.e.snapshot())
        self.assertEqual(self.b.submitted,[])
        self.assertEqual(len(self.c.read()['history']),2)
        self.assertIn('reserved',self.c.read()['reason'])
    def test_genuine_unreserved_shortfall_still_attempts_protection(self):
        self.parent['legs']=[];self.b.orders=[];self.b.pos[0]['qty_available']='11'
        self.e.protect(self.e.snapshot())
        self.assertEqual(len(self.b.submitted),1);self.assertEqual(self.b.submitted[0]['type'],'stop')
    def test_failed_parent_read_aborts_snapshot_before_protect(self):
        def unavailable(identity):raise BrokerError('unavailable')
        self.b.order_by_id=unavailable
        with self.assertRaises(BrokerError):self.e.snapshot()
        self.assertEqual(self.b.submitted,[])
    def test_remaining_stop_quantity_is_used_after_partial_fill(self):
        self.parent['legs'][1].update(qty='11',filled_qty='2',status='partially_filled')
        self.assertEqual(self.e.coverage('ABC',self.e.snapshot()['orders']),9)
    def test_separate_pending_cancel_view_wins_over_parent_held_view(self):
        self.b.orders.append(dict(self.stop,status='pending_cancel'))
        self.assertEqual(self.e.coverage('ABC',self.e.snapshot()['orders']),0)
    def test_invalid_held_stop_price_fails_closed(self):
        self.parent['legs'][1]['stop_price']='NaN'
        with self.assertRaises(ValueError):self.e.snapshot()
        self.assertEqual(self.b.submitted,[])
    def test_review_cycle_keeps_hold_and_submits_nothing(self):
        self.e.cycle();self.assertEqual(self.c.state,REVIEW);self.assertEqual(self.b.submitted,[])

class BrokerLookup(unittest.TestCase):
    def test_parent_lookup_is_fixed_host_get_and_rejects_bad_identity(self):
        b=LiveBroker('fixture','fixture');calls=[]
        b._call=lambda *args:calls.append(args) or {}
        b.order_by_id(PARENT)
        self.assertEqual(calls[0],('GET','https://api.alpaca.markets','/v2/orders/'+PARENT,{'nested':'true'}))
        for bad in ['../positions','https://example.invalid','x'*36]:
            with self.assertRaises(BrokerError):b.order_by_id(bad)
        self.assertEqual(len(calls),1)
