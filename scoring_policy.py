"""Read-only, source-backed policy inventory; never imports the live engine."""
import ast,hashlib,math,re
from datetime import datetime
from pathlib import Path
import market_review as review


def scalar(node):
    if isinstance(node,ast.Constant) and type(node.value) in (str,int,float,bool):return node.value
    if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='D' and len(node.args)==1 and not node.keywords:
        value=ast.literal_eval(node.args[0]);number=float(value)
        if math.isfinite(number):return str(value)
    raise ValueError('Unsupported policy constant')


def limits(path):
    for node in ast.parse(Path(path).read_text()).body:
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='LIMITS' for t in node.targets):
            if not isinstance(node.value,ast.Dict):raise ValueError('Unsupported policy definition')
            return {ast.literal_eval(k):scalar(v) for k,v in zip(node.value.keys,node.value.values)}
    raise ValueError('Policy unavailable')


def weights(path):
    tree=ast.parse(Path(path).read_text());expression=None
    for node in ast.walk(tree):
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='final_score' for t in node.targets) and isinstance(node.value,ast.Call):
            expression=node.value.args[0];break
    def terms(node):
        if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Add):return terms(node.left)+terms(node.right)
        if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Mult) and isinstance(node.left,ast.Name) and isinstance(node.right,ast.Constant):return [(node.left.id,float(node.right.value))]
        raise ValueError('Unsupported score formula')
    out=dict(terms(expression))
    if set(out)!={'trend_score','momentum_score','volume_score','entry_score'} or not math.isclose(sum(out.values()),1):raise ValueError('Score formula changed; audit required')
    return out


def entry_rules_signature(path):
    tree=ast.parse(Path(path).read_text())
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='score_symbol')
    parts=[]
    for node in function.body:
        if isinstance(node,(ast.If,ast.Assign)) and any(isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in ('entry_score','trend_score') for t in n.targets) for n in ast.walk(node)):
            parts.append(ast.dump(node,include_attributes=False))
    return hashlib.sha256('\n'.join(parts).encode()).hexdigest()


def policy(home,root):
    home,root=Path(home),Path(root);cfg=home/'ponder_live/config.py';scanner=root/'market_scanner_v2.py';engine=home/'ponder_live/engine.py'
    try:
        values=limits(cfg);formula=weights(scanner)
        entry_rules_verified=entry_rules_signature(scanner)=='b707cff5e7a59d280801a20c1abf779f862167d2a7d71703d3c0d9411a459eee'
        tif=None
        for node in ast.walk(ast.parse(engine.read_text())):
            if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='payload' for t in node.targets) and isinstance(node.value,ast.Dict):
                fields={k.value:v for k,v in zip(node.value.keys,node.value.values) if isinstance(k,ast.Constant)}
                if 'order_class' in fields and isinstance(fields['order_class'],ast.Constant) and fields['order_class'].value=='bracket':tif=scalar(fields['time_in_force'])
        return {'status':'source_inventory','source_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [cfg,scanner,engine]},
                'technical_weights':formula,'base_limits':values,'approved_score_override':review.read_json(home/'data/score_floor.json') if (home/'data/score_floor.json').exists() else None,
                'base_entry_checks':['Allowed entry zone','Final and entry score floors','Fresh scanner feed and broker trade','Tradable active asset','Price drift at most 0.5%','Cash-only sizing and all risk limits','Market stress, regime and historical-evidence vetoes','Recognized orders and exact broker stop coverage'],
                'news_direct_in_final_score':False,'valuation_direct_in_final_score':False,
                'broad_news_can_affect_regime':True,'regime_note':'The existing broad news-impact heuristic uses validated Finnhub General publication times and dated market context. Missing inputs use the disclosed Neutral 45 fallback; expanded RSS headlines remain research-only.',
                'audited_raw_score_ceilings':{'healthy_entry':88.5 if entry_rules_verified else None,'pullback_entry':84.5 if entry_rules_verified else None,'entry_rules_verified':entry_rules_verified,'scope':'Audited current entry/trend branches, not a probability scale. Source changes require re-audit.'},
                'entry_score_definitions':[{'label':'Pullback','score':90,'rule':'More than 1% and less than 4% below SMA5, above SMA20'},
                    {'label':'Healthy','score':75,'rule':'Between -1% and +2.5% of SMA5, above SMA20'},
                    {'label':'Extended','score':35,'rule':'Other earlier conditions fail; >12% above SMA20 or >5% above SMA5'},
                    {'label':'Below trend','score':20,'rule':'Other earlier conditions fail; below SMA20'},
                    {'label':'Watch','score':50,'rule':'Other branches do not apply'}],
                'new_bracket_time_in_force':tif,'expiry_is_sell_signal':False,
                'overnight_persistence_requires_review':tif=='day',
                'proposed_extra_evidence':['Timestamped company-specific catalyst with original source','Liquidity/spread and quote coverage','Risk-adjusted volatility and position sizing','Independent market breadth/regime evidence','Valuation inputs with fiscal period, debt/dilution and unknowns','Explicit holding thesis and invalidation rules'],
                'default_stops_and_targets':'Fixed 6% stop / 12% target from planned entry; no per-position holding horizon is assigned by current entry logic.',
                'automatic_live_changes':False}
    except (OSError,ValueError,KeyError,TypeError,SyntaxError,StopIteration):return {'status':'unavailable_or_source_changed','automatic_live_changes':False}


def supervise(account,actual,home,watch,valuation_root,now):
    """Research recommendations only; order expiry never liquidates a holding."""
    try:
        collected=datetime.fromisoformat(account['collected_at'].replace('Z','+00:00'))
        fresh=collected.tzinfo is not None and account.get('connected') is True and account.get('identity_verified') is True and account.get('positions_known') is True and 0<=now-collected.timestamp()<=180
    except (KeyError,ValueError,TypeError):fresh=False
    if not fresh:return {'status':'account_unavailable','positions':None,'automatic_sales':False}
    result=[]
    for position in account.get('positions',[])[:10]:
        symbol=position.get('symbol','')
        if not isinstance(symbol,str) or not re.fullmatch(r'[A-Z]{1,5}',symbol):continue
        reasons=[];direction='unknown';source={}
        try:
            bars,source,_=review.history(symbol,home,watch,now)
            if source['missing_sessions']:raise ValueError('incomplete history')
            _,trend=review.trends(bars);direction=trend['direction']
        except (OSError,ValueError,KeyError,TypeError):reasons.append('Trend evidence unavailable or incomplete; no bearish or bullish assumption is made.')
        metrics={}
        try:metrics=review.read_json(Path(valuation_root)/(symbol+'.json'),100000)
        except (OSError,ValueError,TypeError):pass
        entry=next((r for r in reversed(actual.get('fills',[])) if r.get('symbol')==symbol and r.get('side')=='buy'),{})
        recommendation='review_required'
        if direction=='bearish_daily_alignment':reasons.append('Completed daily price/SMA alignment is bearish; assess the thesis and risk before considering an exit.')
        elif direction=='bullish_daily_alignment':
            recommendation='hold_for_review_with_protection';reasons.append('Daily trend alignment remains constructive; this does not establish future upside or justify a longer horizon alone.')
        else:reasons.append('Alignment is mixed/unknown; review existing entry thesis rather than automatically extending a losing trade.')
        pending=[]
        for o in account.get('open_orders') or []:
            if o.get('symbol')==symbol and o.get('time_in_force')=='day':pending.append(o.get('expires_at'))
        if not any(o.get('symbol')==symbol and o.get('type')=='limit' for o in account.get('open_orders') or []):
            reasons.append('No broker-held profit target is observed in this snapshot; preserve current stop protection while the exit thesis is reviewed.')
        if pending:reasons.append('DAY exit orders are observed; persistent broker protection needs resolution before an overnight holding policy can be activated.')
        result.append({'symbol':symbol,'qty':position.get('qty'),'observed_mark':position.get('current_price'),'trend':direction,'trend_source':source,
                       'current_entry_evidence':entry.get('recorded_plan'),'assigned_holding_horizon':None,'suggested_analysis_horizon':'short_term_technical',
                       'longer_horizon_authorized_by_evidence':False,'review_again_seconds':900,'recommendation':recommendation,'reasons':reasons,
                       'observed_day_exit_expirations':pending,'company_metrics_status':metrics.get('status','unavailable'),
                       'order_expiry_is_exit_signal':False,'automatic_sale':False})
    return {'status':'research_only','positions':result,'automatic_sales':False,
            'policy':'Intraday reassessment proposes hold/review/exit evaluation. No end-of-day liquidation, automatic holding-period extension or live order changes.'}
