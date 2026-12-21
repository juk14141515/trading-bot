"""Operator page. Binds to 127.0.0.1 only; reach it through an SSH tunnel."""
import hmac, json, os, secrets, time
from collections import deque
from flask import Flask, jsonify, request, Response
from .control import StartRefused, RUNNING, REVIEW
from .broker import BrokerError
from .config import LIMITS

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Ponder Live Control</title>
<style>body{font:15px system-ui;background:#0e1116;color:#e6edf3;max-width:760px;margin:20px auto;padding:0 14px}
.b{display:inline-block;padding:3px 12px;border-radius:12px;font-weight:700}.PAUSED{background:#7d5a00}.RUNNING{background:#1a7f37}.REVIEW_REQUIRED{background:#a40e26}
button{font:inherit;padding:10px 18px;border-radius:8px;border:0;margin:4px 6px 4px 0;cursor:pointer}
.go{background:#1a7f37;color:#fff}.pa{background:#9a6700;color:#fff}.cl{background:#a40e26;color:#fff}.nt{background:#30363d;color:#e6edf3}
table{width:100%;border-collapse:collapse}td{padding:5px 4px;border-bottom:1px solid #30363d}.ok{color:#3fb950}.no{color:#f85149}
.card{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:14px;margin:12px 0}small{color:#8b949e}</style>
<h2>Ponder Live Control</h2><div class=card id=top>loading...</div>
<div class=card><b>Controls</b><br><br>
<button class=go onclick="act('start','START')">Start</button>
<button class=pa onclick="act('pause')">Pause</button>
<button class=nt onclick="act('clear-review','CLEAR')">Clear review</button><br>
<small>Start enables new entries only if every check below passes. Pause blocks new entries; stop protection continues.</small></div>
<div class=card><b>Readiness score</b> <span id=hs></span><table id=hr></table><small>Fixed parameters, no AI in the loop. GREEN 75+ normal, YELLOW 55-74 stricter entries, RED below 55 or any hard fail pauses automatically. Market and health pauses resume themselves after about 10 minutes of GREEN (within 24h); manual pauses, loss halts and reviews never do.</small></div>
<div class=card><b>Checks</b><table id=ck></table></div>
<div class=card><b>Research evidence</b> <small id=rg></small><table id=rd></table><table id=rr></table></div>
<div class=card><b>Positions</b><table id=po></table></div>
<div class=card><b>Close all positions</b> <small>(separate action; also pauses)</small><br>
<button class=cl onclick="act('close-all','CLOSE')">Close all positions</button></div>
<div class=card><b>Recent changes</b><table id=hi></table></div>
<script>const T="__TOKEN__";
async function load(){const r=await fetch('api/status');const s=await r.json();
top.innerHTML=`<span class="b ${s.state}">${s.state}</span> &nbsp; ${s.reason||''}<br><small>Equity $${s.equity} &middot; cash $${s.cash} &middot; day ${s.day_loss}% &middot; drawdown ${s.drawdown}% &middot; last action: ${s.action||'-'}</small>`;
hs.innerHTML=`<span class="b ${s.health.level=='GREEN'?'RUNNING':s.health.level=='YELLOW'?'PAUSED':'REVIEW_REQUIRED'}">${s.health.score} ${s.health.level}</span>`;
hr.innerHTML=s.health.rows.map(r=>`<tr><td>${r.name}</td><td>${Math.round(r.score*100)}%</td><td><small>${r.detail}</small></td></tr>`).join('');
rg.innerHTML=`Regime: ${s.research.regime.label} (${s.research.regime.score}) ${s.research.block?'- ENTRIES BLOCKED: '+s.research.block:s.research.bump?'- stricter thresholds +'+s.research.bump:''}`;
rd.innerHTML=s.research.datasets.map(d=>`<tr><td class=${d.status=='used'?'ok':'no'}>${d.status}</td><td>${d.name}</td><td><small>${d.reason}</small></td></tr>`).join('');
rr.innerHTML=s.research.recent.map(x=>`<tr><td><small>${(x.at||'').slice(11,19)}</small></td><td>${x.symbol||''}</td><td><small>${x.veto||x.why||(x.notes||[]).join('; ')}</small></td></tr>`).join('');
ck.innerHTML=s.checks.map(c=>`<tr><td class=${c.ok?'ok':'no'}>${c.ok?'PASS':'FAIL'}</td><td>${c.name}</td><td><small>${c.detail}</small></td></tr>`).join('');
po.innerHTML=s.positions.length?s.positions.map(p=>`<tr><td>${p.symbol}</td><td>${p.qty}</td><td>$${p.value}</td><td>${p.pl}</td></tr>`).join(''):'<tr><td>none</td></tr>';
hi.innerHTML=s.history.map(h=>`<tr><td><small>${h.at.slice(0,19)}</small></td><td>${h.to}</td><td><small>${h.reason}</small></td></tr>`).join('')}
async function act(a,w){let c='';if(w){c=prompt('Type '+w+' to confirm');if(c!==w)return}
const r=await fetch('api/'+a,{method:'POST',headers:{'Content-Type':'application/json','X-Token':T},body:JSON.stringify({confirm:c})});
const j=await r.json();if(!r.ok)alert(j.error||'refused');load()}
load();setInterval(load,10000)</script>"""


def create_app(engine, user, password):
    app = Flask(__name__)
    token = secrets.token_urlsafe(24)
    ctl = engine.c
    secret_path = os.path.join(engine.data_dir, 'proxy.secret')
    if not os.path.exists(secret_path):
        fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as h: h.write(secrets.token_urlsafe(32))
    proxy_secret = open(secret_path).read().strip()
    posts = deque(maxlen=12)

    @app.before_request
    def guard():
        via_site = hmac.compare_digest(request.headers.get('X-Live-Proxy', ''), proxy_secret) and request.remote_addr == '127.0.0.1'
        a = request.authorization
        if not via_site and not (a and hmac.compare_digest(a.username or '', user) and hmac.compare_digest(a.password or '', password)):
            return Response('login required', 401, {'WWW-Authenticate': 'Basic realm="ponder-live"'})
        if request.method == 'POST':
            now = time.time()
            while posts and now - posts[0] > 60: posts.popleft()
            if len(posts) >= 10:
                return jsonify(error='too many actions; wait a minute'), 429
            posts.append(now)
            if not hmac.compare_digest(request.headers.get('X-Token', ''), token):
                return jsonify(error='bad token'), 403

    @app.get('/')
    def index():
        return PAGE.replace('__TOKEN__', token)

    def _health():
        h = engine.health or {'score': 0, 'level': 'RED', 'rows': []}
        return {'score': h['score'], 'level': h['level'], 'rows': h['rows']}

    def _research():
        if engine.ev is None:
            return {'regime': {'label': 'n/a', 'score': 0}, 'block': None, 'bump': 0, 'datasets': [], 'recent': []}
        return engine.ev.summary()

    def _promo():
        try:
            d = os.path.join(engine.data_dir, 'research', 'promotion.json')
            j = json.load(open(d))
            fam = [dict(name=k, status=v.get('status'), events=v.get('events'), holdout_mean=v.get('holdout_mean'),
                        t=v.get('holdout_t_by_session'), failed=(v.get('failed') or [])[:2]) for k, v in j['families'].items()]
            order = {'APPROVED': 0, 'CANDIDATE': 1, 'WATCH': 2, 'REVOKED': 3, 'INSUFFICIENT': 4, 'REJECTED': 5}
            return dict(generated_at=j.get('generated_at'), families=sorted(fam, key=lambda x: order.get(x['status'], 9)))
        except Exception:
            return dict(generated_at=None, families=[])

    def _replay():
        try:
            j = json.load(open(os.path.join(engine.data_dir, 'research', 'replay_latest.json')))
            if (j.get('method') or {}).get('session_aware') is not True:
                return None
            out = dict(generated_at=j['generated_at'], data_through=j['data_through'], windows={}, method=j.get('method'))
            for k, w in j['windows'].items():
                out['windows'][k] = {v: dict(ret=r['return_pct'], trades=r['closed_trades'], win=r['win_rate'], mdd=r['max_drawdown_pct'],
                                             seen=r['funnel']['live_style_candidates'], ok=r['funnel']['score_ok'], aff=r['funnel']['affordable'])
                                     for v, r in w['variants'].items()}
            return out
        except Exception:
            return None

    def _fills():
        try:
            return engine.fills.summary() if engine.fills else None
        except Exception:
            return None

    @app.get('/api/session')
    def session_token():
        return jsonify(token=token)

    def _limits():
        L = LIMITS
        pct = lambda k: f"{float(L[k])*100:g}%"
        return [('Max per position', pct('max_position_pct')), ('Max invested', pct('max_gross_pct')),
                ('Max open positions', str(L['max_positions'])), ('Risk per trade', pct('risk_per_trade_pct')),
                ('Stop loss / take profit', f"{pct('stop_loss_pct')} / {pct('take_profit_pct')}"),
                ('New trades per day', str(L['max_trades_per_day'])), ('Daily loss halt', pct('daily_loss_halt_pct')),
                ('Weekly loss halt', pct('weekly_loss_halt_pct')), ('Drawdown halt (review)', pct('drawdown_halt_pct')),
                ('Minimum scores', f"{L['min_final_score']} final / {L['min_entry_score']} entry"),
                ('No entries', f"first {L['no_entry_first_min']} / last {L['no_entry_last_min']} min of session")]

    def _extra(snap):
        a, clock = snap['account'], snap['clock']
        pos = [{'symbol': p['symbol'], 'qty': p['qty'], 'value': p['market_value'], 'pl': p['unrealized_pl'],
                'entry': p.get('avg_entry_price'), 'price': p.get('current_price'), 'plpc': p.get('unrealized_plpc')} for p in snap['positions']]
        orders = [{'symbol': o.get('symbol'), 'side': o.get('side'), 'qty': o.get('qty'), 'type': o.get('type'),
                   'status': o.get('status'), 'stop': o.get('stop_price'), 'limit': o.get('limit_price')} for o in snap['orders']][:25]
        return dict(buying_power=a.get('buying_power'), last_equity=a.get('last_equity'), positions=pos, orders=orders,
                    market={'open': clock.get('is_open'), 'next_open': clock.get('next_open'), 'next_close': clock.get('next_close')})

    @app.get('/api/status')
    def status():
        c = ctl.read()
        try:
            snap = engine.snapshot()
            checks = engine.checks(snap)
            a, k = snap['account'], snap['risk']
            ex = _extra(snap)
            pos = [{'symbol': p['symbol'], 'qty': p['qty'], 'value': p['market_value'], 'pl': p['unrealized_pl']} for p in snap['positions']]
            return jsonify(extra=ex, limits=_limits(), intents=engine.i.recent(10), broker_ok=True, state=c['state'], reason=c.get('reason'), equity=a['equity'], cash=a['cash'],
                           day_loss=f"{k['day_loss_pct']*100:.2f}", drawdown=f"{k['drawdown_pct']*100:.2f}",
                           checks=checks, positions=pos, history=c.get('history', [])[-8:][::-1],
                           action=engine.last.get('action'), health=_health(), research=_research(), promotion=_promo(), fills=_fills(), replay=_replay())
        except Exception:
            return jsonify(extra=None, limits=_limits(), intents=[], broker_ok=False, state=c['state'], reason=c.get('reason'), equity='?', cash='?', day_loss='?', drawdown='?',
                           checks=[{'name': 'Broker reachable', 'ok': False, 'detail': 'read failed', 'blocking': True}],
                           positions=[], history=c.get('history', [])[-8:][::-1], action='broker read failed',
                           health=_health(), research=_research(), promotion=_promo(), fills=_fills(), replay=_replay())

    def need(word):
        body = request.get_json(silent=True) or {}
        if body.get('confirm') != word:
            return jsonify(error=f'type {word} to confirm'), 400

    @app.post('/api/start')
    def start():
        bad = need('START')
        if bad: return bad
        try:
            engine.start()
            return jsonify(ok=True)
        except StartRefused as e:
            return jsonify(error=str(e)), 409
        except BrokerError:
            return jsonify(error='broker unreachable; not started'), 503

    @app.post('/api/pause')
    def pause():
        ctl.pause('paused by operator')
        return jsonify(ok=True)

    @app.post('/api/clear-review')
    def clear():
        bad = need('CLEAR')
        if bad: return bad
        try:
            engine.clear_review()
            return jsonify(ok=True)
        except StartRefused as e:
            return jsonify(error=str(e)), 409
        except BrokerError:
            return jsonify(error='broker unreachable'), 503

    @app.post('/api/close-all')
    def close_all():
        bad = need('CLOSE')
        if bad: return bad
        try:
            engine.close_all()
            return jsonify(ok=True)
        except Exception:
            ctl.require_review('close-all outcome uncertain')
            return jsonify(error='close-all outcome uncertain; review required'), 502

    return app
