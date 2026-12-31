import csv
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def read_json(path, maximum=8_000_000):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size>maximum:
        return {}
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeError):
        return {}


def numeric(value):
    try:
        number=float(value)
        return number if math.isfinite(number) else None
    except (ValueError, TypeError, OverflowError):
        return None


def finality(root,now):
    """Validate the existing maturity attestation without timezone dependencies
    on the optional Windows worker. Epoch opens/closes come from the publisher's
    exchange calendar; no weekday calendar is inferred from prices.
    """
    calendar_path=root/'maturity_calendar.json'
    if not calendar_path.exists():calendar_path=root/'curated/calendar.json'
    value=read_json(calendar_path,2_000_000)
    try:
        fetched=numeric(value['fetched_at'])
        if value['schema']!=1 or value['source']!='alpaca-calendar' or fetched is None or not -300<=now.timestamp()-fetched<=72*3600:raise ValueError
        start,end=value['start'],value['end']
        if not start<=now.date().isoformat()<=end:raise ValueError
        records=value['sessions'];checked=[];previous=''
        if not isinstance(records,list) or not 1<=len(records)<=20000:raise ValueError
        for record in records:
            day=record['date'];opened=numeric(record['open']);closed=numeric(record['close'])
            parsed=datetime.strptime(day,'%Y-%m-%d')
            if (day<=previous or not start<=day<=end or parsed.weekday()>=5 or opened is None or closed is None
                    or not 0<closed-opened<=8*3600 or datetime.fromtimestamp(opened,timezone.utc).date().isoformat()!=day
                    or datetime.fromtimestamp(closed,timezone.utc).date().isoformat()!=day):raise ValueError
            checked.append({'date':day,'open':opened,'close':closed});previous=day
        fingerprint=digest([start,end,checked]);index={r['date']:i for i,r in enumerate(checked)}
        def accepts(row):
            i=index.get(row.get('session'));observed=numeric(row.get('outcome_observed_at'))
            horizon=checked[i+1:i+6] if i is not None else []
            return (str(row.get('maturity_version'))=='1' and row.get('calendar_digest')==fingerprint and len(horizon)==5
                    and row.get('horizon_end')==horizon[-1]['date'] and observed is not None
                    and horizon[-1]['close']+7200<=observed<=now.timestamp()+1)
        accepts.sessions=[r["date"] for r in checked]
        return accepts
    except (KeyError,TypeError,ValueError,OverflowError,OSError):return None


def broad_summary(root,now):
    value=read_json(root/'broad_market.json',1_000_000)
    stamp=numeric(value.get('updated_at'))
    if value.get('version')!=1 or stamp is None or not 0<=now.timestamp()-stamp<=1800:return {'fresh':False,'coverage':{},'tops':{}}
    coverage={key:value.get('coverage',{}).get(key) for key in ('eligible_listed_us_symbols','seen','fresh','scored_current','unscanned')}
    tops={}
    for horizon in ('short','medium','long'):
        tops[horizon]=[{key:r.get(key) for key in ('symbol','price','trend','scores','asof')}
                       for r in value.get('tops',{}).get(horizon,[])[:10] if isinstance(r,dict)]
    return {'fresh':True,'asof':value.get('asof'),'analysis_version':value.get('analysis_version'),
            'coverage':coverage,'tops':tops,'scope':'Rotating supported US listings; partial coverage is not market-wide breadth'}


def expansion_summary(root,now):
    value=read_json(root/'expansion.json',500_000)
    if value.get('version')!=1 or value.get('execution_enabled') is not False:return {'available':False,'reason':'Expanded research report unavailable'}
    stamp=numeric(value.get('updated_at'))
    fresh=stamp is not None and 0<=now.timestamp()-stamp<=1800
    fields=('updated_at','family_count','variant_count','coverage','families','common_fields','role_fields','news_observed_at',
            'trading_observed_at','examples','baseline_comparison','limitations','execution_enabled','automatic_promotion')
    return dict({key:value.get(key) for key in fields},available=True,fresh=fresh)


def load(root, now):
    root=Path(root)
    market=read_json(root/'market/manifest.json')
    problems=[];datasets={}
    for descriptor in market.get('datasets', [])[:32]:
        identifier=descriptor.get('id','')
        if len(identifier)!=64 or any(c not in '0123456789abcdef' for c in identifier):
            problems.append('Invalid market dataset identity');continue
        path=root/'market'/(identifier+'.json')
        data=read_json(path)
        if not data:
            problems.append('Published dataset unavailable');continue
        # Publisher dataset identifiers are hashes of canonical JSON bytes.
        if digest(data)!=identifier:
            problems.append('Market dataset hash mismatch');continue
        bars=data.get('bars',[])
        if not 21<=len(bars)<=4000:
            problems.append('Dataset outside supported history bounds');continue
        previous='';valid=[]
        for bar in bars:
            stamp=str(bar.get('timestamp',''))
            values=[numeric(bar.get(k)) for k in ('open','high','low','close','volume')]
            if (not stamp or stamp<=previous or stamp[:10]>now.date().isoformat() or None in values
                or not (0<values[2]<=min(values[0],values[3])<=max(values[0],values[3])<=values[1]) or values[4]<0):
                valid=[];break
            previous=stamp;valid.append(bar)
        if not valid:
            problems.append('Invalid OHLCV history');continue
        symbol=str(descriptor.get('symbol',''))
        if symbol.isalpha() and symbol.isupper() and len(symbol)<=6:
            datasets[symbol]={'bars':valid,'id':identifier,'feed':descriptor.get('feed'),'asof':descriptor.get('last_session')}
    events=[];rejected=0;seen=set();accepts=finality(root,now)
    if accepts is None:problems.append('Verified research maturity calendar unavailable; outcome rows withheld')
    event_path=root/'curated/events.csv'
    if event_path.is_file() and not event_path.is_symlink() and event_path.stat().st_size<=20_000_000:
        with event_path.open(encoding='utf-8-sig',newline='') as stream:
            for index,row in enumerate(csv.DictReader(stream)):
                if index>=100000:
                    problems.append('Event row limit reached');break
                value=numeric(row.get('bracket_5d'));mature=numeric(row.get('ret_5d'));score=numeric(row.get('score'))
                session=row.get('session','');identifier=row.get('event_id','')
                try:datetime.strptime(session,'%Y-%m-%d')
                except ValueError:rejected+=1;continue
                try:
                    entered=datetime.fromisoformat(row.get('ts_utc','').replace('Z','+00:00'))
                    observed=entered.tzinfo is not None and entered<=now
                except (ValueError,TypeError):observed=False
                if row.get('valid')!='1' or value is None or mature is None or not observed or abs(value)>100 or session>now.date().isoformat() or not identifier or identifier in seen or accepts is None or not accepts(row):
                    rejected+=1;continue
                seen.add(identifier)
                events.append({'id':identifier,'session':session,'at':row.get('ts_utc'), 'symbol':row.get('symbol','')[:12],
                               'family':row.get('family','unknown')[:60],'regime':row.get('regime','unknown')[:60],
                               'net_pct':value,'score':score})
    if not events:problems.append('No usable matured research events')
    live_fills=[];live_export_available=False
    live_path=root/'curated/live_fills.csv'
    if live_path.is_file() and not live_path.is_symlink() and live_path.stat().st_size<=2_000_000:
        with live_path.open(encoding='utf-8-sig',newline='') as stream:
            reader=csv.DictReader(stream)
            live_export_available=bool(reader.fieldnames and 'ret_pct' in reader.fieldnames)
            for index,row in enumerate(reader):
                if index>=10000:break
                value=numeric(row.get('ret_pct'))
                if value is not None:live_fills.append({'symbol':row.get('symbol','')[:12],'ret_pct':value,
                                                       'entry_slip_bps':numeric(row.get('entry_slip_bps'))})
    manifest=read_json(root/'curated/manifest.json')
    candidates=read_json(root/'candidates.json')
    if isinstance(candidates,dict):candidates=candidates.get('candidates',candidates.get('top_candidates',[]))
    if not isinstance(candidates,list):candidates=[]
    source={'calendar_sessions':accepts.sessions if accepts else [],'market':market,'datasets':datasets,'events':events,'rejected_events':rejected,'problems':problems,
            'manifest':manifest,'candidates':candidates[:30], 'sec':read_json(root/'sec/latest.json'),
            'bot':read_json(root/'bot_status.json'),'health':read_json(root/'health.json'),
            'operations':read_json(root/'operations.json'),'account':read_json(root/'account.json'),
            'security':read_json(root/'security.json'),'news':read_json(root/'news.json'),
            'live_fills':live_fills,'live_export_available':live_export_available,
            'broad_market':broad_summary(root,now),'valuation':read_json(root/'valuation.json',65536),
            'fill_observations':read_json(root/'fill_observations.json',1_000_000),
            'learning':read_json(root/'learning.json',500_000),
            'expansion':expansion_summary(root,now),
            'research_nominations':read_json(root/'research_nominations.json',500_000),
            'paper_notifications':read_json(root/'paper_notifications.json',4096)}
    # Timestamp-only report rewrites must not be mistaken for new evidence.
    source['revision']=digest({'datasets':{s:d['id'] for s,d in datasets.items()},'events':events,
                               'sec':source['sec'].get('revision'),'candidates':candidates[:30],'closed_fills':live_fills,
                               'broad_market':source['broad_market']})
    return source
