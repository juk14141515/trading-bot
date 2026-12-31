import json,tempfile,unittest
from pathlib import Path
from strategy_followup import review
NOW=1798671600
class Followup(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.home=Path(self.tmp.name);(self.home/'data/research').mkdir(parents=True)
        self.audit={'source_sha256':'csv-one','calendar_digest':'calendar-one','families':[{'family':'etf_setups','full_history':{'review':{'events':100,'sessions':50,'symbols':8,'mean_pct':.3,'profit_factor':1.3},'review_cost_sensitivity':[{'round_trip_cost_pct':.5,'mean_pct':-.1}]}}]}
        self.formal={'source_sha256':'csv-one','calendar_digest':'calendar-one','generated_at':'2026-12-30T23:00:00Z','families':{'etf_setups':{'status':'WATCH','failed':['Not enough statistical support']}}}
    def write(self): (self.home/'data/research/promotion.json').write_text(json.dumps(self.formal))
    def test_positive_history_is_review_only_with_frozen_forward_counts(self):
        self.write();team={'experiments':[{'spec':{'family':'etf_setups','data_assumptions':{'cost':.1}},'new_matured_events':3},{'spec':{'family':'etf_setups','data_assumptions':{'cost':.1}},'new_matured_events':5}]}
        r=review(self.audit,team,self.home,NOW);row=r['rows'][0]
        self.assertTrue(r['formal_report_source_matched']);self.assertEqual(row['formal_status'],'WATCH');self.assertEqual(row['research_action'],'forward_review_rotation');self.assertEqual(row['largest_visible_forward_sample'],5);self.assertFalse(row['live_rotation_enabled']);self.assertIn('nonpositive',row['reason'])
    def test_mismatched_or_stale_formal_reports_cannot_justify_promotion(self):
        for change in [{'source_sha256':'other'},{'calendar_digest':'other'},{'generated_at':'2026-12-20T23:00:00Z'}]:
            old=self.formal.copy();self.formal.update(change);self.write();r=review(self.audit,{},self.home,NOW);self.assertFalse(r['formal_report_source_matched']);self.assertEqual(r['rows'][0]['formal_status'],'unavailable');self.formal=old
    def test_negative_or_sparse_results_are_not_added_to_live_rotation(self):
        self.write();stats=self.audit['families'][0]['full_history']['review'];stats['mean_pct']=-1
        self.assertEqual(review(self.audit,{},self.home,NOW)['rows'][0]['research_action'],'rework_and_compare')
        stats['events']=10;self.assertEqual(review(self.audit,{},self.home,NOW)['rows'][0]['research_action'],'collect_more_evidence')
