"""Fast private views over published observations; no broker or network clients."""
import json,time
from datetime import datetime
from pathlib import Path
from flask import jsonify,redirect,render_template,request,session

HOME=Path('/home/ubuntu/ponder-live/data')
ROOT=Path('/home/ubuntu/trading-bot')
NEWS=Path('/srv/ponder-evidence-sources/latest.json')
MOVERS=Path('/srv/ponder-market-movers/latest.json')

def read(path,limit=1_000_000):
    try:
        if path.is_symlink():return {}
        with path.open('rb') as f:raw=f.read(limit+1)
        if len(raw)>limit:return {}
        value=json.loads(raw);return value if isinstance(value,dict) else {}
    except (OSError,ValueError,TypeError):return {}

def stamp(value):
    try:
        if type(value) in (int,float):return float(value)
        d=datetime.fromisoformat(value.replace('Z','+00:00'))
        return d.timestamp() if d.tzinfo else 0
    except (ValueError,TypeError,AttributeError,OverflowError):return 0

def fresh(value,now,ttl):return 0<=now-stamp(value)<=ttl

def engine_status(now=None):
    now=time.time() if now is None else now;h=read(HOME/'health.json');c=read(HOME/'control.json')
    return {'state':c.get('state') if c.get('state') in ('RUNNING','PAUSED','REVIEW_REQUIRED') else 'UNKNOWN',
            'health':h.get('level','UNKNOWN'),'score':h.get('score'),'protected':h.get('protected'),
            'observed_at':h.get('at'),'fresh':fresh(h.get('at'),now,90)}

def summary(now=None):
    now=time.time() if now is None else now
    h=read(HOME/'health.json');c=read(HOME/'control.json')
    account=read(ROOT/'transition_state/account/latest.json',2_000_000)
    verified=account.get('connected') is True and account.get('identity_verified') is True
    a=account.get('account',{}) if verified else {}
    watch=read(Path('/srv/ponder-market-watch/latest.json'))
    state=c.get('state') if c.get('state') in ('RUNNING','PAUSED','REVIEW_REQUIRED') else 'UNKNOWN'
    return {'observed_at':now,'engine':{'state':state,'health':h.get('level','UNKNOWN'),'score':h.get('score'),
        'protected':h.get('protected'),'observed_at':h.get('at'),'fresh':fresh(h.get('at'),now,90)},
        'account':{'equity':a.get('equity'),'cash':a.get('cash'),'positions':account.get('positions',[]) if verified else [],
                   'verified':verified,'fresh':verified and fresh(account.get('collected_at'),now,600),'observed_at':account.get('collected_at')},
        'coverage':watch.get('coverage',{}),
        'execution_enabled':False}

def news_view(topic='all',now=None):
    from evidence_sources import TOPICS,LIVE_CHANNELS
    now=time.time() if now is None else now;report=read(NEWS)
    if topic!='all' and topic not in TOPICS:raise ValueError('Unknown topic')
    rows=[]
    for row in report.get('news',[])[:300]:
        if not isinstance(row,dict) or not fresh(row.get('datetime'),now,172800):continue
        if topic!='all' and topic not in row.get('topics',[]):continue
        row=dict(row);row['published_label']=datetime.fromtimestamp(row['datetime']).strftime('%b %d · %H:%M UTC')
        row['age_minutes']=int((now-row['datetime'])//60);rows.append(row)
    from regime_inputs import news_input
    gate_news=news_input(now=now)
    gate_news={k:v for k,v in gate_news.items() if k!='items'}
    return {'gate_news':gate_news,'report':report,'rows':rows,'topic':topic,'topics':TOPICS,'live_channels':LIVE_CHANNELS,
            'fresh':not report.get('budget_exhausted') and fresh(report.get('updated_at'),now,900) and report.get('validated_feeds',0)>0}

def register(app):
    @app.after_request
    def shared_product_shell(response):
        if (response.status_code==200 and response.mimetype=='text/html'
                and request.path.startswith('/command/') and not response.is_streamed
                and session.get('authenticated') is True):
            raw=response.get_data(as_text=True)
            if '<body' in raw and '</head>' in raw and 'data-ponder-shell' not in raw:
                raw=raw.replace('</head>','<link rel="stylesheet" href="/static/site_shell.css?v=1"></head>',1)
                end=raw.index('>',raw.index('<body'))+1
                raw=raw[:end]+render_template('site_shell.html',shell_engine=engine_status())+raw[end:]
                raw=raw.replace('</body>','<script src="/static/site_shell.js?v=1" defer></script></body>',1)
                from new_ponder_site.performance import version_assets
                response.set_data(version_assets(raw));response.headers['Cache-Control']='private, no-store'
        return response
    def private(response):response.headers['Cache-Control']='private, no-store';return response
    @app.get('/command/overview')
    def product_overview():
        if session.get('authenticated') is not True:return redirect('/login')
        return private(app.make_response(render_template('site_overview.html',status=summary())))
    @app.get('/api/site/health')
    def product_health():
        if session.get('authenticated') is not True:return jsonify(error='Sign in required'),401
        return private(jsonify(engine=engine_status()))
    @app.get('/api/site/summary')
    def product_summary():
        if session.get('authenticated') is not True:return jsonify(error='Sign in required'),401
        return private(jsonify(summary()))
    @app.get('/command/news')
    def product_news():
        if session.get('authenticated') is not True:return redirect('/login')
        try:value=news_view(request.args.get('topic','all'))
        except ValueError:return jsonify(error='Unknown topic'),400
        return private(app.make_response(render_template('site_news.html',**value)))
    @app.get('/api/research/news')
    def product_news_status():
        if session.get('authenticated') is not True:return jsonify(error='Sign in required'),401
        try:value=news_view(request.args.get('topic','all'))
        except ValueError:return jsonify(error='Unknown topic'),400
        return private(jsonify(value))
    @app.get('/command/movers')
    def product_movers():
        if session.get('authenticated') is not True:return redirect('/login')
        r=read(MOVERS);r['fresh']=fresh(r.get('updated_at'),time.time(),900)
        return private(app.make_response(render_template('site_movers.html',report=r)))
