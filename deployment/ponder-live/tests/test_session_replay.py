import copy
import csv
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest

from ponder_live import dataset, replay
from ponder_live.maturity import Calendar, MaturityError
from ponder_live.replay_evidence import PIT
from ponder_live.evidence import Evidence
from tests.maturity_fixtures import calendar, stamp


def utc(value):return datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()


class SessionReplay(unittest.TestCase):
    def setUp(self):
        self.now=utc('2026-12-31T23:00:00Z')
        self.payload,_=calendar(self.now)
        self.payload['sessions']=[r for r in self.payload['sessions'] if r['date']!='2026-12-25']
        next(r for r in self.payload['sessions'] if r['date']=='2026-12-24')['close']=utc('2026-12-24T18:00:00Z')
        self.cal=Calendar(self.payload,self.now)

    def row(self,session='2026-12-18',value=-1,symbol='AAA'):
        return stamp(dict(event_id=symbol+'-'+session,valid='1',family='shadow_setups',symbol=symbol,session=session,
                    ts_utc=session+'T15:00:00Z',ret_5d=value,bracket_5d=value,entry_price='50',score='80',in_session='1'),self.cal)

    def test_long_holiday_weekend_does_not_substitute_elapsed_days(self):
        row=self.row();pit=PIT([row],dataset.COLUMNS,self.cal)
        before=pit.at('2026-12-28').datasets()[0]
        after=pit.at('2026-12-29').datasets()[0]
        self.assertEqual(before['matured'],0) # Dec 28 is only the fifth session, not yet closed at open.
        self.assertEqual(after['matured'],1)

    def test_early_close_is_available_next_open_but_not_before_fifth_close(self):
        pit=PIT([self.row('2026-12-17')],dataset.COLUMNS,self.cal)
        self.assertEqual(pit.at('2026-12-24').datasets()[0]['matured'],0)
        self.assertEqual(pit.at('2026-12-28').datasets()[0]['matured'],1)

    def test_future_return_changes_do_not_change_past_decisions(self):
        rows=[self.row('2026-12-16',-1),self.row('2026-12-18',-6,'BBB')]
        changed=copy.deepcopy(rows);changed[1]['bracket_5d']=12;changed[1]['ret_5d']=12
        a=PIT(rows,dataset.COLUMNS,self.cal).at('2026-12-24')
        b=PIT(changed,dataset.COLUMNS,self.cal).at('2026-12-24')
        self.assertEqual(a.summary,b.summary);self.assertEqual(a.rules(),b.rules())

    def test_future_signal_is_not_in_historical_validity_denominator(self):
        past=self.row('2026-12-16');future=self.row('2026-12-30',1,'BBB')
        p=PIT([past,future],dataset.COLUMNS,self.cal)
        self.assertEqual(p.at('2026-12-24').datasets()[0]['events'],1)

    def test_in_memory_and_production_aggregation_agree(self):
        rows=[self.row('2026-12-16',(-1 if i%2 else 1),'S'+str(i)) for i in range(40)]
        with tempfile.TemporaryDirectory() as tmp:
            research=Path(tmp)/'research';research.mkdir()
            (research/'calendar.json').write_text(json.dumps(self.payload))
            with (research/'events.csv').open('w') as h:
                writer=csv.DictWriter(h,fieldnames=dataset.COLUMNS);writer.writeheader();writer.writerows(rows)
            live=Evidence(tmp,tmp,now_fn=lambda:self.now)
            reconstructed=PIT(rows,dataset.COLUMNS,self.cal).at('2026-12-31')
            self.assertEqual(live.datasets(),reconstructed.datasets())
            self.assertEqual(live.strategy(),reconstructed.strategy())
            self.assertEqual(live.assess('S0'),reconstructed.assess('S0'))

    def test_price_loader_excludes_preclose_cache_even_when_now_is_later(self):
        with tempfile.TemporaryDirectory() as tmp:
            bars=[dict(d=d,o=100,h=101,l=99,c=100) for d in ['2026-12-23','2026-12-24']]
            (Path(tmp)/'SPY.json').write_text(json.dumps(dict(fetched_at=utc('2026-12-24T17:00:00Z'),bars=bars)))
            result=replay.load_bars(tmp,self.cal)
            self.assertEqual(list(result['SPY']),['2026-12-23'])

    def test_replay_requires_calendar_and_rebuilt_schema(self):
        with self.assertRaises(MaturityError):PIT([],[],self.cal)
        with self.assertRaises(MaturityError):replay.run_window([],dataset.COLUMNS,{},'2026-12-18','2026-12-24')

    def test_initial_half_ramp_prevents_unaffordable_whole_share(self):
        row=self.row('2026-12-16');row['entry_price']='80'
        days=['2026-12-16','2026-12-17']
        bars={'AAA':{d:dict(o=80,h=81,l=79,c=80) for d in days}}
        result=replay.run_window([row],dataset.COLUMNS,bars,days[0],days[-1],variants=('no_gates',),calendar=self.cal)
        self.assertEqual(result['variants']['no_gates']['funnel']['affordable'],0)
        self.assertFalse(result['method']['exact_live_replay'])
        json.dumps(result,allow_nan=False)

    def test_missing_price_for_open_position_withholds_report(self):
        row=self.row('2026-12-16')
        bars={'AAA':{'2026-12-16':dict(o=50,h=51,l=49,c=50)}}
        with self.assertRaisesRegex(MaturityError,'completed price'):
            replay.run_window([row],dataset.COLUMNS,bars,'2026-12-16','2026-12-17',variants=('no_gates',),calendar=self.cal)

    def test_open_above_target_precedes_later_low_touch(self):
        days=self.cal.horizon('2026-12-16')
        bars={d:dict(o=115,h=116,l=90,c=100) for d in days}
        result=dataset.outcomes(bars,['2026-12-16']+days,0,100,True,days[-1])
        self.assertEqual(result['bracket_exit'],'target');self.assertAlmostEqual(result['bracket_5d'],14.9)

    def test_proceeds_from_todays_exit_cannot_fund_todays_entries(self):
        rows=[self.row('2026-12-16',symbol=s) for s in ['AAA','BBB','CCC']]
        rows.append(self.row('2026-12-17',symbol='DDD'))
        bars={s:{'2026-12-16':dict(o=50,h=51,l=49,c=50),
                 '2026-12-17':dict(o=50,h=60,l=49,c=56)} for s in ['AAA','BBB','CCC','DDD']}
        result=replay.run_window(rows,dataset.COLUMNS,bars,'2026-12-16','2026-12-17',variants=('no_gates',),calendar=self.cal)
        # The three end-of-day exits cannot free a position slot for an earlier same-day signal.
        self.assertEqual(result['variants']['no_gates']['funnel']['entered'],3)
        self.assertEqual(result['variants']['no_gates']['closed_trades'],3)
