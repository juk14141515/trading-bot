"""Authenticated, read-only visibility into the independent research team."""
import secrets
import json
import hashlib
import io
import time
import zipfile
import re
import sqlite3
from pathlib import Path
from flask import jsonify, redirect, render_template, request, send_file, session
from ponder_team_brief import brief


def register(app, report=Path('/srv/ponder-research-team/latest.json'),audit_root=Path('/srv/ponder-gate-audit')):
    from new_ponder_site.site_views import register as register_site
    register_site(app)
    from new_ponder_site.review_bin_views import register as register_review_bin
    register_review_bin(app)

    @app.get('/command/learning')
    def learning_review_page():
        if session.get('authenticated') is not True:return redirect('/login')
        value={}
        try:
            from market_review import read_json
            value=read_json(Path('/srv/ponder-learning/latest.json'),500_000)
            value['fresh']=0<=time.time()-value['generated_at']<=3600
            value['expanded_rankings']=read_json(Path('/srv/ponder-strategy-expansion/rankings.json'),2_000_000)
            value['generated_label']=time.strftime('%Y-%m-%d %H:%M UTC',time.gmtime(value['generated_at']))
        except (OSError,ValueError,TypeError):pass
        from research_review_bin import read as review_read
        value['review_bin']=review_read(Path('/srv/ponder-review-bin/latest.json'),4_000_000)
        offset=request.args.get('review_offset','0')
        if offset!='0':
            if not offset.isdecimal() or int(offset)>1000000:return jsonify(error='Invalid review page'),400
            from research_review_bin import Bin
            db=Bin(Path('/var/lib/ponder-review-bin/review.sqlite3'))
            try:value['review_bin']=db.report(time.time(),int(offset))
            finally:db.close()
        session.setdefault('review_bin_csrf',secrets.token_urlsafe(24))
        return render_template('learning_review.html',learning=value,review_bin_csrf=session['review_bin_csrf'])

    @app.get('/api/research/learning')
    def learning_review_status():
        if session.get('authenticated') is not True:return jsonify(error='Sign in required'),401
        try:
            from market_review import read_json
            value=read_json(Path('/srv/ponder-learning/latest.json'),500_000)
            value.update(fresh=0<=time.time()-value['generated_at']<=3600)
        except (OSError,ValueError,KeyError,TypeError):return jsonify(status='unavailable',execution_enabled=False),503
        response=jsonify(value);response.headers['Cache-Control']='private, no-store';return response

    @app.get('/command/review')
    def market_review_page():
        if session.get('authenticated') is not True:return redirect('/login')
        return render_template('market_review.html')

    @app.get('/api/research/review')
    @app.get('/api/research/review/<symbol>')
    def market_review_status(symbol=None):
        if session.get('authenticated') is not True:return jsonify(error='Sign in required'),401
        if symbol is not None and not re.fullmatch(r'[A-Z][A-Z.]{0,9}',symbol):return jsonify(error='Invalid symbol'),400
        from market_review import summary,detail
        try:
            value=detail(symbol) if symbol else summary()
            if symbol:
                from market_review import read_json
                try:value['expanded_research']=read_json(Path('/srv/ponder-strategy-expansion/symbols')/(symbol+'.json'),250_000)
                except (OSError,ValueError,TypeError):value['expanded_research']={'status':'not_observed_in_expansion_yet'}
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
            return jsonify(status='unavailable',message='Completed candle history or review data is not available yet.',execution_enabled=False),503
        response=jsonify(value);response.headers['Cache-Control']='private, no-store';return response

    @app.get('/command/watch/vault.zip')
    def scanner_vault_download():
        if session.get('authenticated') is not True:return redirect('/login')
        root=Path('/home/ubuntu/trading-bot/research_vault')
        if root.is_symlink() or not root.exists():return jsonify(error='Scanner notes are not available yet'),503
        buffer=io.BytesIO();total=0
        with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(root.rglob('*.md')):
                if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):continue
                size=path.stat().st_size
                if size>1_000_000 or total+size>20_000_000:return jsonify(error='Vault export exceeds size limit'),413
                total+=size;archive.writestr(str(path.relative_to(root)),path.read_bytes())
        buffer.seek(0)
        response=send_file(buffer,as_attachment=True,download_name='Ponder-Research-Vault.zip',mimetype='application/zip')
        response.headers['Cache-Control']='private, no-store';return response

    @app.get('/command/watch')
    def market_watch_page():
        if session.get('authenticated') is not True:return redirect('/login')
        return render_template('market_watch.html')

    @app.get('/api/research/watch')
    @app.get('/api/research/watch/<symbol>')
    def market_watch_status(symbol=None):
        if session.get('authenticated') is not True:return jsonify(error='Sign in required'),401
        if symbol is not None and not re.fullmatch(r'[A-Z][A-Z.]{0,9}',symbol):return jsonify(error='Invalid symbol'),400
        root=Path('/srv/ponder-market-watch')
        path=root/'symbols'/(symbol+'.json') if symbol else root/'latest.json'
        try:
            if path.is_symlink() or path.stat().st_size>1_000_000:raise ValueError('Invalid report')
            value=json.loads(path.read_bytes())
            age=time.time()-value.get('updated_at',value.get('fetched_at',0))
            value.update(fresh=0<=age<=172800,age_seconds=round(age))
            if symbol:
                valuation=Path('/srv/ponder-valuation/symbols')/(symbol+'.json')
                try:
                    if valuation.is_symlink() or valuation.stat().st_size>100000:raise ValueError('Invalid valuation')
                    extra=json.loads(valuation.read_bytes())
                    extra['fresh']=0<=time.time()-extra.get('observed_at',0)<=172800
                    value['valuation']=extra
                except (OSError,ValueError,TypeError):value['valuation']={'status':'not_yet_collected','valuation_label':'unknown_intrinsic_value'}
        except (OSError,ValueError,TypeError):
            return jsonify(status='unavailable',execution_enabled=False),503
        response=jsonify(value);response.headers['Cache-Control']='private, no-store';return response

    @app.get('/command/team')
    def research_team_page():
        if session.get('authenticated') is not True:return redirect('/login')
        from new_ponder_site.command_center.modules import MODULES
        return render_template('research_team.html',modules=MODULES)

    @app.get('/api/research/team')
    def research_team_status():
        if session.get('authenticated') is not True:return jsonify(error='Sign in required'),401
        try:
            if report.is_symlink() or report.stat().st_size>2_000_000:raise ValueError('Invalid report')
            raw=report.read_bytes();value=json.loads(raw)
            if value.get('version')!=1:raise ValueError('Unsupported report')
            age=time.time()-value['last_tick']
            value['fresh']=0<=age<720
            value['age_seconds']=round(age)
            value['brief']=brief(value)
            notification_raw=b''
            try:
                with open('/srv/ponder-research-notify/latest.json','rb') as handle:
                    notification_raw=handle.read(16001)
                if len(notification_raw)>16000:raise ValueError('Oversized notification status')
                notice=json.loads(notification_raw)
                if isinstance(notice,dict):value['notifications']=notice
            except (OSError,ValueError):pass
            audit_raw=b'';value['gate_audit']={}
            for name in ('audit','forward'):
                try:
                    with (audit_root/(name+'.json')).open('rb') as handle:extra=handle.read(131073)
                    if len(extra)>131072:raise ValueError('Oversized audit')
                    audit=json.loads(extra)
                    if isinstance(audit,dict) and audit.get('version')==1:
                        value['gate_audit'][name]=audit;audit_raw+=extra
                except (OSError,ValueError):pass
            etag=hashlib.sha256(raw+notification_raw+audit_raw+str(value['fresh']).encode()).hexdigest()
            if request.if_none_match.contains(etag):
                response=app.response_class(status=304);response.set_etag(etag)
                response.headers['Cache-Control']='private, no-store';return response
        except (OSError,ValueError,TypeError,KeyError):
            value={'fresh':False,'state':'unavailable','roles':[],'activity':[],
                   'execution_enabled':False,'message':'Research team report is not available yet.'}
        response=jsonify(value);response.headers['Cache-Control']='private, no-store'
        if value.get('version')==1:response.set_etag(etag)
        return response

    @app.get('/command/team/worker.zip')
    def research_team_download():
        if session.get('authenticated') is not True:return redirect('/login')
        response=send_file('/opt/ponder-research-team/downloads/Ponder-Research-Team.zip',as_attachment=True,download_name='Ponder-Research-Team.zip')
        response.headers['Cache-Control']='private, no-store';return response

    @app.get('/command/team/inputs.zip')
    def research_team_input_snapshot():
        if session.get('authenticated') is not True:return redirect('/login')
        # A fixed, bounded export for the owner's PC; no paths or URLs come from the request.
        market=Path('/srv/ponder-research-data');manifest=json.loads((market/'manifest.json').read_text())
        paths=[(market/'manifest.json','market/manifest.json')]
        for row in manifest.get('datasets',[])[:32]:
            identifier=row.get('id','')
            if len(identifier)==64 and all(c in '0123456789abcdef' for c in identifier):
                paths.append((market/(identifier+'.json'),'market/'+identifier+'.json'))
        paths.extend((Path('/home/ubuntu/ponder-live/data/research')/name,'curated/'+name) for name in ('events.csv','manifest.json','calendar.json'))
        paths.extend((Path('/srv/ponder-team-observations')/name,name) for name in ('health.json','bot_status.json','operations.json','account.json','security.json','news.json'))
        paths.extend([(Path('/srv/ponder-research-sec/latest.json'),'sec/latest.json'),
                      (Path('/srv/ponder-market-watch/latest.json'),'broad_market.json'),
                      (Path('/srv/ponder-valuation/latest.json'),'valuation.json'),
                      (Path('/srv/ponder-learning/latest.json'),'learning.json'),
                      (Path('/srv/ponder-strategy-expansion/latest.json'),'expansion.json'),
                      (Path('/srv/ponder-research-nominations/latest.json'),'research_nominations.json'),
                      (Path('/srv/ponder-review-bin/latest.json'),'review_bin.json'),
                      (Path('/srv/ponder-team-observations/live_fills.json'),'fill_observations.json'),
                      (Path('/srv/ponder-team-observations/paper_notifications.json'),'paper_notifications.json'),
                      (Path('/home/ubuntu/trading-bot/top_10_candidates_v2.json'),'candidates.json')])
        total=0;buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
            for path,name in paths:
                if path.is_symlink() or not path.is_file():continue
                size=path.stat().st_size
                if size>8_000_000 or total+size>16_000_000:return jsonify(error='Snapshot exceeds export limits'),413
                total+=size;archive.writestr(name,path.read_bytes())
        buffer.seek(0)
        response=send_file(buffer,as_attachment=True,download_name='Ponder-Team-Inputs.zip',mimetype='application/zip')
        response.headers['Cache-Control']='private, no-store';return response
