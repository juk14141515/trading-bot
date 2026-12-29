"""Durable role assignments, expiring leases, evidence-linked notes and frozen experiments."""
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from .inputs import digest


class Queue:
    def __init__(self,path):
        path=Path(path);path.parent.mkdir(mode=0o750,parents=True,exist_ok=True)
        if path.is_symlink():raise ValueError('Queue must not be a symlink')
        self.db=sqlite3.connect(path,timeout=5)
        self.db.row_factory=sqlite3.Row
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, role TEXT, bucket INTEGER, state TEXT, attempts INTEGER DEFAULT 0, lease REAL, error TEXT, UNIQUE(role,bucket));
          CREATE TABLE IF NOT EXISTS results(role TEXT PRIMARY KEY, payload TEXT);
          CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY, at REAL, role TEXT, event TEXT, detail TEXT);
          CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY, at REAL, role TEXT, revision TEXT, payload TEXT);
          CREATE TABLE IF NOT EXISTS experiments(id TEXT PRIMARY KEY, at REAL, revision TEXT, spec TEXT);
          CREATE TABLE IF NOT EXISTS forward(experiment TEXT,event TEXT,value REAL,PRIMARY KEY(experiment,event));
          CREATE INDEX IF NOT EXISTS notes_latest ON notes(at DESC);
          CREATE INDEX IF NOT EXISTS tasks_ready ON tasks(state,id);
        ''');self.db.commit()

    def close(self):self.db.close()

    def schedule(self,roles,now,code_version=None):
        with self.db:
            for role in roles:
                bucket=int(now//role['cadence'])
                self.db.execute("INSERT OR IGNORE INTO tasks(role,bucket,state) VALUES (?,?,'queued')",(role['id'],bucket))
                prior=self.db.execute('SELECT payload FROM results WHERE role=?',(role['id'],)).fetchone()
                if code_version and prior and json.loads(prior[0]).get('code_version')!=code_version:
                    self.db.execute("UPDATE tasks SET state='queued',attempts=0 WHERE role=? AND bucket=? AND state!='running'",(role['id'],bucket))
            self.db.execute("UPDATE tasks SET state=CASE WHEN attempts<3 THEN 'queued' ELSE 'failed' END,error='lease_expired' WHERE state='running' AND lease<?",(now,))
            self.db.execute("DELETE FROM activity WHERE id NOT IN (SELECT id FROM activity ORDER BY id DESC LIMIT 2000)")

    def claim(self,now):
        self.db.execute('BEGIN IMMEDIATE')
        row=self.db.execute("SELECT * FROM tasks WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
        if row:self.db.execute("UPDATE tasks SET state='running',attempts=attempts+1,lease=? WHERE id=?",(now+120,row['id']))
        self.db.commit()
        return dict(row) if row else None

    def event(self,at,role,event,detail):
        with self.db:self.db.execute('INSERT INTO activity(at,role,event,detail) VALUES (?,?,?,?)',(at,role,event,detail[:300]))

    def results(self):
        return {r['role']:json.loads(r['payload']) for r in self.db.execute('SELECT * FROM results')}

    def finish(self,task,payload,now):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO results VALUES (?,?)',(task['role'],json.dumps(payload,allow_nan=False)))
            state='queued' if payload['status']=='failed' and task['attempts']+1<3 else 'failed' if payload['status']=='failed' else 'completed'
            self.db.execute("UPDATE tasks SET state=?,lease=NULL,error=? WHERE id=?",(state,payload.get('error'),task['id']))
            note={'headline':payload['headline'],'findings':payload.get('findings',[]),'revision':payload.get('revision'),
                  'metrics':payload.get('metrics',{})}
            self.db.execute('INSERT OR IGNORE INTO notes VALUES (?,?,?,?,?)',(digest({'role':task['role'],**note}),now,task['role'],payload.get('revision'),json.dumps(note)))
            for spec in payload.get('hypotheses',[]):
                self.db.execute('INSERT OR IGNORE INTO experiments VALUES (?,?,?,?)',(digest(spec),now,payload['revision'],json.dumps(spec)))

    def observe_forward(self,events,assumptions=None,as_of=None):
        as_of=time.time() if as_of is None else as_of
        for experiment in self.db.execute('SELECT * FROM experiments').fetchall():
            spec=json.loads(experiment['spec'])
            if assumptions is not None and spec.get('data_assumptions')!=assumptions:continue
            for row in events:
                try:
                    timestamp=datetime.fromisoformat(row['at'].replace('Z','+00:00'))
                    if timestamp.tzinfo is None:continue
                    entered=timestamp.timestamp()
                except (ValueError,TypeError,AttributeError):continue
                if entered<=experiment['at'] or entered>as_of or row['family']!=spec['family']:continue
                if spec.get('regime') is not None and row['regime']!=spec['regime']:continue
                if spec.get('minimum_score') is not None and (row['score'] is None or row['score']<spec['minimum_score']):continue
                with self.db:
                    self.db.execute('INSERT OR IGNORE INTO forward VALUES (?,?,?)',(experiment['id'],row['id'],row['net_pct']))

    def dashboard(self):
        activity=[dict(r) for r in self.db.execute('SELECT at,role,event,detail FROM activity ORDER BY id DESC LIMIT 80')]
        notes=[dict(r) for r in self.db.execute('SELECT at,role,revision,payload FROM notes ORDER BY at DESC LIMIT 30')]
        for note in notes:
            note['payload']=json.loads(note['payload'])
            note['payload']['evidence_fields']=list(note['payload'].pop('metrics',{}))
        experiments=[]
        for row in self.db.execute('SELECT e.*,count(f.event) AS observed,avg(f.value) AS mean_pct FROM experiments e LEFT JOIN forward f ON e.id=f.experiment GROUP BY e.id ORDER BY e.at DESC LIMIT 30'):
            experiments.append({'id':row['id'],'registered_at':row['at'],'spec':json.loads(row['spec']),
                                'new_matured_events':row['observed'],'mean_modeled_net_pct':row['mean_pct'],
                                'status':'legacy_definition_needs_review' if 'data_assumptions' not in json.loads(row['spec']) else 'awaiting_new_matured_data' if not row['observed'] else 'review_required'})
        return {'activity':activity,'notes':notes,'experiments':experiments,
                'queue':{r[0]:r[1] for r in self.db.execute('SELECT state,count(*) FROM tasks GROUP BY state')},
                'task_total':self.db.execute('SELECT count(*) FROM tasks').fetchone()[0]}
