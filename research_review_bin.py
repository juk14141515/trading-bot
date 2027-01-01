"""Owner review workflow over published evidence. No network or trading controls."""
import hashlib,json,os,re,sqlite3,tempfile,time
from datetime import datetime
from pathlib import Path

STATE=Path('/var/lib/ponder-review-bin');PUBLISH=Path('/srv/ponder-review-bin')

def packed(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(value):return hashlib.sha256(packed(value).encode()).hexdigest()
def read(path,maximum=2_000_000):
    try:
        if path.is_symlink():return {}
        with path.open('rb') as f:raw=f.read(maximum+1)
        value=json.loads(raw) if len(raw)<=maximum else {};return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}
def epoch(value):
    if type(value) in (int,float):return float(value)
    try:
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'));return parsed.timestamp() if parsed.tzinfo else None
    except (ValueError,TypeError,OverflowError):return None
def fresh(value,now,ttl):
    value=epoch(value);return value is not None and 0<=now-value<=ttl

def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700);path.parent.chmod(0o700)
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,prefix='.'+path.name,delete=False) as f:
        json.dump(value,f,allow_nan=False);f.flush();os.fsync(f.fileno());name=f.name
    os.chmod(name,0o600);os.replace(name,path)

def issue(key,title,priority,evidence,next_step,link,kind='operational'):
    return {'key':key,'title':str(title)[:180],'priority':priority,'evidence':str(evidence)[:1400],
            'next_step':str(next_step)[:600],'link':link,'kind':kind}

def collect(now,paths=None):
    defaults={'broad_market':Path('/srv/ponder-market-watch/latest.json'),'engine':Path('/srv/ponder-team-observations/health.json'),'control':Path('/home/ubuntu/ponder-live/data/control.json'),
      'regime':Path('/home/ubuntu/trading-bot/static/research/market_regime_filter_latest.json'),'team':Path('/srv/ponder-research-team/latest.json'),'news':Path('/srv/ponder-evidence-sources/latest.json'),
      'learning':Path('/srv/ponder-learning/latest.json'),'expansion':Path('/srv/ponder-strategy-expansion/latest.json'),
      'nominations':Path('/srv/ponder-research-nominations/latest.json'),'security':Path('/srv/ponder-team-observations/security.json')}
    paths=defaults if paths is None else paths;values={k:read(p) for k,p in paths.items()};sources={}
    def source(name,stamp,ttl,rows,valid=True,complete=True):sources[name]={'fresh':fresh(stamp,now,ttl) and valid,'observed_at':epoch(stamp),'items':rows,'complete':complete}
    broad=values.get('broad_market',{});rows=[]
    if broad.get('coverage',{}).get('summary_index_pending',0):rows.append(issue('summary_index','Broad-market summary index is incomplete',3,
      str(broad['coverage']['summary_index_pending'])+' cached histories still need indexing.','Let the bounded index refresh finish; partial ranking coverage must stay explicit.','/command/watch','data'))
    source('broad_market',broad.get('updated_at'),900,rows,valid=broad.get('version')==1 and isinstance(broad.get('coverage'),dict))
    h=values.get('engine',{});c=values.get('control',{});rows=[]
    if h.get('state')=='REVIEW_REQUIRED' or c.get('state')=='REVIEW_REQUIRED':rows.append(issue('review_hold','Live engine requires review',0,c.get('reason') or 'Existing live review hold is active.','Verify current broker protection and original incident; use live controls only after the underlying cause is fixed.','/command/live'))
    if h.get('protected') is False:rows.append(issue('protection','Live position protection needs verification',0,'The latest engine report does not confirm protection.','Inspect the broker-backed live protection checks immediately. Reviewing this item does not alter orders.','/command/live'))
    if h.get('level') in ('RED','UNKNOWN'):rows.append(issue('health','Live health '+h['level'],0,'Health source reports '+h['level'],'Inspect current hard checks and engine freshness.','/command/live'))
    source('engine',h.get('at'),300,rows,valid=h.get('state') in ('RUNNING','PAUSED','REVIEW_REQUIRED') and h.get('level') in ('GREEN','YELLOW','RED') and type(h.get('protected')) is bool)
    team=values.get('team',{});rows=[]
    for role in team.get('roles',[])[:32]:
        status=role.get('status',role.get('state'))
        if status not in ('blocked','needs_review','failed'):continue
        title=role.get('name',role.get('id','Research role'))+' · '+status.replace('_',' ')
        evidence=role.get('headline','')+'; '+'; '.join(str(r) for r in role.get('findings',[])[:2])
        rows.append(issue(str(role.get('id')),title,1 if status=='failed' else 2,evidence,
          'Review the role evidence and missing inputs. Research labels alone do not establish a live failure.','/command/team','research'))
    source('team',team.get('last_tick'),900,rows,valid=team.get('version')==1 and len(team.get('roles',[]))>=16)
    news=values.get('news',{});rows=[]
    for feed in news.get('sources',[])[:100]:
        if feed.get('check_fresh') is True and feed.get('status') in ('available','validated','current','ok'):continue
        if feed.get('check_fresh') is True and feed.get('last_success_at') and not feed.get('failure_code'):continue
        rows.append(issue(str(feed.get('id','unknown')),'News source needs review: '+str(feed.get('id')),3,
          'Status '+str(feed.get('status'))+'; '+str(feed.get('failure_code') or 'Collection/freshness needs verification'),
          'Check the existing endpoint and timestamps. Unavailable sources must not count as corroboration.','/command/news','data'))
    source('news',news.get('updated_at'),1800,rows,valid=news.get('version') in (1,2) and bool(news.get('sources')))
    if 'regime' in values:
        regime=values['regime'];rows=[]
        if regime.get('inputs_ready') is not True:
            rows.append(issue('validated_inputs','Live regime inputs need verification',1,
              'News: '+str(regime.get('news_input',{}).get('status'))+'; market: '+str(regime.get('market_input',{}).get('status')),
              'Restore original provider and market timestamps. Neutral 45 is an unavailable-data fallback, not proof of no news risk.','/command/news','data'))
        source('regime',regime.get('generated_at'),600,rows,valid=regime.get('version')=='validated-inputs-v1' and type(regime.get('inputs_ready')) is bool)
    learning=values.get('learning',{});rows=[]
    for family in learning.get('strategy_followup',{}).get('rows',[])[:20]:
        if family.get('formal_status') not in ('WATCH','REJECTED','INSUFFICIENT'):continue
        rows.append(issue(str(family.get('family')),str(family.get('family'))+' · research follow-up',3,
          str(family.get('research_action'))+'; '+str(family.get('reason')),
          'Continue the declared forward review or rework. Do not treat source scores as validated win probabilities.','/command/learning','research'))
    source('strategy',learning.get('generated_at'),3600,rows,valid=learning.get('strategy_followup',{}).get('formal_report_source_matched') is True and len(learning.get('strategy_followup',{}).get('rows',[]))>=8)
    expanded=values.get('expansion',{});rows=[]
    for family in expanded.get('families',[])[:20]:
        blockers=family.get('latest_batch_blockers',{})
        if blockers:rows.append(issue(str(family.get('family')),str(family.get('family'))+' · missing research inputs',3,
          '; '.join(str(k).replace('_',' ') for k in blockers),
          'Verify metadata/history coverage. Missing data remains unknown; do not relax live filters to fill a research list.','/command/learning','data'))
    source('expansion',expanded.get('updated_at'),1800,rows,valid=expanded.get('version')==1 and len(expanded.get('families',[]))>=9)
    nominations=values.get('nominations',{});rows=[]
    for flag in nominations.get('flags',[])[:300]:
        key=str(flag.get('source'))+':'+str(flag.get('symbol'))
        rows.append(issue(key,str(flag.get('symbol'))+' · '+str(flag.get('source'))+' opportunity flag',3,
          'Source score '+str(flag.get('source_score'))+'; '+str(flag.get('reason')),
          'Inspect the current symbol evidence and independently re-scan. This flag is not a live trade instruction.','/command/learning','opportunity'))
    for key,count in nominations.get('source_problems',{}).items():
        if count:rows.append(issue('source:'+key,'Research handoff input needs review',3,str(key).replace('_',' '),
          'Verify the original paper/shadow source and observation times. Stale data cannot be refreshed by republishing it.','/command/learning','data'))
    source('nominations',nominations.get('updated_at'),1800,rows,valid=nominations.get('version')==1)
    problems=nominations.get('source_problems',{})
    prefixes=[]
    if any(k.startswith('paper_') and v for k,v in problems.items()):prefixes.append('paper:')
    if problems.get('shadow_report_missing_or_stale'):prefixes.append('shadow:')
    if nominations.get('flags_truncated'):prefixes+=['paper:','shadow:','intraday_shadow:']
    sources['nominations']['incomplete_prefixes']=prefixes
    security=values.get('security',{});rows=[]
    for key,value in security.get('checks',{}).items():
        if value is not True:rows.append(issue(key,'Security verification: '+key.replace('_',' '),1,str(value),
          'Compare the current policy with the known baseline; preserve access and investigate before changes.','/command/security','security'))
    source('security',security.get('checked_at'),7200,rows,valid=bool(security.get('checks')))
    stale=[issue(name,'Source needs refresh: '+name,1 if name in ('engine','broad_market') else 2,
                 'Current source evidence is missing, stale or future-dated. Prior issues remain unresolved until fresh evidence arrives.',
                 'Refresh or inspect the original publisher; absence of a warning is not proof of a fix.','/command/live' if name=='engine' else '/command/watch' if name=='broad_market' else '/command/learning','data')
           for name,value in sources.items() if not value['fresh']]
    sources['source_freshness']={'fresh':True,'observed_at':now,'items':stale};return sources

class Bin:
    def __init__(self,path):
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        if path.is_symlink():raise ValueError('Review database symlink rejected')
        self.db=sqlite3.connect(path,timeout=3);self.db.row_factory=sqlite3.Row
        self.db.executescript('''CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY,source TEXT,item_key TEXT,created REAL,changed REAL,source_at REAL,condition TEXT,workflow TEXT,assignee TEXT,snooze_until REAL,payload TEXT,signature TEXT);
          CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,item TEXT,at REAL,actor TEXT,action TEXT,note TEXT,payload TEXT);
          CREATE INDEX IF NOT EXISTS by_item ON events(item,id DESC);
          CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value REAL);''');self.db.commit()
    def close(self):self.db.close()
    def event(self,identity,now,actor,action,note,payload=None):self.db.execute('INSERT INTO events(item,at,actor,action,note,payload) VALUES(?,?,?,?,?,?)',(identity,now,actor,action,note,packed(payload or {})))
    def ingest(self,sources,now):
        with self.db:
            for source,snapshot in sources.items():
                if not snapshot['fresh']:
                    self.db.execute("UPDATE items SET condition='unknown' WHERE source=? AND condition!='cleared'",(source,));continue
                identities=[]
                for raw in snapshot['items']:
                    raw={k:raw[k] for k in ('key','title','priority','evidence','next_step','link','kind')};identity=digest([source,raw['key']]);identities.append(identity)
                    old=self.db.execute('SELECT * FROM items WHERE id=?',(identity,)).fetchone();signature=digest(raw)
                    if not old:
                        self.db.execute('INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(identity,source,raw['key'],now,now,snapshot['observed_at'],'active','new','user',0,packed(raw),signature));self.event(identity,now,'source','opened','Flag observed',raw)
                    else:
                        changed=signature!=old['signature'] or old['condition']=='cleared';workflow='new' if changed and (old['workflow']=='closed' or raw['priority']==0) else old['workflow']
                        self.db.execute("UPDATE items SET changed=?,source_at=?,condition='active',workflow=?,payload=?,signature=? WHERE id=?",(now if changed else old['changed'],snapshot['observed_at'],workflow,packed(raw),signature,identity))
                        if changed:self.event(identity,now,'source','evidence_changed','Published evidence changed',raw)
                for old in self.db.execute("SELECT id,item_key FROM items WHERE source=? AND condition!='cleared'",(source,)).fetchall():
                    if old['id'] not in identities:
                        if snapshot.get('complete') is False or any(old['item_key'].startswith(prefix) for prefix in snapshot.get('incomplete_prefixes',[])):
                            self.db.execute("UPDATE items SET condition='unknown' WHERE id=?",(old['id'],));continue
                        self.db.execute("UPDATE items SET condition='cleared',workflow='closed',changed=?,source_at=?,snooze_until=0 WHERE id=?",(now,snapshot['observed_at'],old['id']));self.event(old['id'],now,'source','source_cleared','Fresh source no longer reports this condition')
            self.db.execute("INSERT OR REPLACE INTO meta VALUES('collected',?)",(now,))
    def action(self,identity,action,now,note='',hours=4):
        if not re.fullmatch(r'[a-f0-9]{64}',identity):raise ValueError('Invalid review item')
        if action not in ('seen','snooze','request_assistant','self_review','needs_fix','recheck'):raise ValueError('Unknown review action')
        if not isinstance(note,str) or len(note)>1000:raise ValueError('Note exceeds limits')
        if type(hours) not in (int,float) or not 0<hours<=168:raise ValueError('Snooze must be within seven days')
        with self.db:
            row=self.db.execute('SELECT * FROM items WHERE id=?',(identity,)).fetchone()
            if row is None:raise ValueError('Review item unavailable')
            workflow={'seen':'seen','snooze':'snoozed','request_assistant':'review_requested','self_review':'seen','needs_fix':'needs_fix','recheck':'recheck_requested'}[action]
            assignee='assistant' if action=='request_assistant' else 'user' if action=='self_review' else row['assignee']
            self.db.execute('UPDATE items SET workflow=?,assignee=?,snooze_until=?,changed=? WHERE id=?',(workflow,assignee,now+hours*3600 if action=='snooze' else 0,now,identity))
            self.event(identity,now,'owner',action,note)
    def report(self,now,offset=0):
        if type(offset) is not int or not 0<=offset<=1000000:raise ValueError('Invalid review page')
        rows=[]
        for record in self.db.execute("SELECT * FROM items ORDER BY CASE WHEN condition='cleared' THEN 1 ELSE 0 END,CAST(json_extract(payload,'$.priority') AS INTEGER),changed DESC,id LIMIT 300 OFFSET ?",(offset,)):
            row=dict(record);payload=json.loads(row.pop('payload'));row.pop('signature');row.update(payload)
            row['snoozed']=row['workflow']=='snoozed' and row['snooze_until']>now
            if row['workflow']=='snoozed' and not row['snoozed']:row['workflow']='new'
            row['history']=[dict(r) for r in self.db.execute('SELECT at,actor,action,note FROM events WHERE item=? ORDER BY id DESC LIMIT 5',(row['id'],))]
            rows.append(row)
        collected=self.db.execute("SELECT value FROM meta WHERE key='collected'").fetchone();collected=collected[0] if collected else 0
        rows.sort(key=lambda r:(r['condition']=='cleared',r['snoozed'],r['priority'],-r['changed']))
        counts=dict(self.db.execute("SELECT sum(condition!='cleared') AS open,sum(condition!='cleared' AND json_extract(payload,'$.priority')=0) AS critical,sum(condition!='cleared' AND assignee='assistant') AS assistant_queue,sum(condition!='cleared' AND workflow='snoozed' AND snooze_until>?) AS snoozed,sum(condition='cleared') AS source_cleared,count(*) AS total FROM items",(now,)).fetchone());counts={k:v or 0 for k,v in counts.items()}
        return {'version':1,'updated_at':now,'pagination':{'offset':offset,'limit':300,'total':counts['total'],'previous_offset':max(0,offset-300) if offset else None,'next_offset':offset+300 if offset+len(rows)<counts['total'] else None},'collected_at':collected,'fresh':fresh(collected,now,180),'execution_enabled':False,'automatic_trading_changes':False,'items':rows,
          'counts':counts,
          'note':'Assistant assignments queue work for a requested chat review; no background repair agent is launched. Reviewed/snoozed items do not clear engine holds or change trading.'}

def run(state=STATE,publish=PUBLISH,now=None,paths=None):
    now=time.time() if now is None else now;sources=collect(now,paths);db=Bin(Path(state)/'review.sqlite3')
    try:db.ingest(sources,now);result=db.report(now);save(Path(publish)/'latest.json',result);return result
    finally:db.close()

if __name__=='__main__':
    result=run();print(packed({'counts':result['counts'],'execution_enabled':False}))
