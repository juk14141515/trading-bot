"""Authenticated owner chat and a narrowly scoped outbound PC-worker protocol."""
import io
import json
import secrets
import time
from pathlib import Path
import zipfile
import os
import subprocess
from urllib.request import Request,build_opener,ProxyHandler
from ponder_conversation.model import NoRedirect
from flask import Blueprint, abort, jsonify, render_template, request, session, send_file

from ponder_conversation.store import Store
from ponder_conversation.phone import document, fallback, EXPLANATIONS
from flask import Response
from ponder_team_brief import brief
from ponder_attention import signature as attention_signature,receipt as attention_receipt,PATH as ATTENTION_PATH

ORIGIN='https://dashboard.ponderinvestai.com'


def context():
    try:
        path=Path('/srv/ponder-research-team/latest.json')
        if path.stat().st_size>2_000_000:raise ValueError('Oversized report')
        report=json.loads(path.read_text());value=brief(report)
        result={key:value[key] for key in ('fresh','headline','engine_summary','as_of','counts')}
        result['actions']=[{key:row.get(key) for key in ('id','title','why','next_step','evidence')} for row in value['actions']]
        result['roles']=[{key:row.get(key) for key in ('id','name','status','headline','checked_at')} | {'findings':[str(v)[:350] for v in row.get('findings',[])[:2]]} for row in report.get('roles',[])[:16]]
        audit_path=Path('/srv/ponder-gate-audit/audit.json')
        try:
            if audit_path.stat().st_size>131072:raise ValueError('Oversized audit')
            audit=json.loads(audit_path.read_text())
            if not isinstance(audit,dict) or audit.get('version')!=1:raise ValueError('Unsupported audit')
            result['gate_audit']={'as_of':audit.get('as_of'),'conclusion':audit.get('conclusion'),
                'current_share_mode':audit.get('fractional_readiness',{}).get('current_engine'),
                'fractional_enabled':False,'deployed_sample':audit.get('comparisons',{}).get('deployed'),
                'completed_sample':audit.get('comparisons',{}).get('completed_fixed_original_boundary'),
                'live_settings_changed':False}
        except (OSError,ValueError,TypeError,AttributeError):pass
        from research_review_bin import read as review_read
        review=review_read(Path('/srv/ponder-review-bin/latest.json'),4_000_000)
        result['review_bin']={'counts':review.get('counts',{}),'fresh':0<=time.time()-review.get('collected_at',0)<=180,
            'items':[{k:item.get(k) for k in ('id','title','priority','condition','assignee','next_step')}
                     for item in review.get('items',[]) if item.get('condition')!='cleared'][:8],
            'execution_enabled':False,'assistant_assignments_start_only_when_requested':True}
        return result
    except (OSError,ValueError,KeyError):return {'fresh':False,'headline':'Current Ponder reports unavailable'}


def register(app,root=Path('/var/lib/ponder-conversation'),phone_root=Path('/var/lib/ponder-voice'),control=None):
    bp=Blueprint('ponder_conversation',__name__)
    def privileged(action,value=None):
        if control is not None:return control(action,value or {})
        try:
            result=subprocess.run(['/usr/bin/sudo','-n','/usr/bin/python3','-I','/opt/ponder-conversation/ponder_conversation/owner_control.py',action],
                input=json.dumps(value or {}),capture_output=True,text=True,timeout=18)
            if result.returncode or len(result.stdout)>4096:raise ValueError('Owner control unavailable')
            data=json.loads(result.stdout)
            if not isinstance(data,dict) or data.get('error'):raise ValueError('Owner control unavailable')
            return data
        except Exception:abort(400,description='Owner control could not be completed. Verify the setup; existing secrets are not shown.')
    def store():return Store(root/'conversation.sqlite3')
    def owner(write=False):
        if session.get('authenticated') is not True:abort(401)
        if write:
            if request.headers.get('Origin')!=ORIGIN:abort(403)
            token=session.get('ponder_talk_csrf')
            if not token or not secrets.compare_digest(request.headers.get('X-Ponder-CSRF',''),token):abort(403)
            if request.content_length is None or request.content_length>12000:abort(413)
    def chat(db):
        return db.owner_chat()
    def device(db):
        header=request.headers.get('Authorization','')
        digest=db.device(header[7:] if header.startswith('Bearer ') else '')
        if not digest:abort(401)
        return digest

    @bp.get('/command/voice')
    def page():
        owner();session.setdefault('ponder_talk_csrf',secrets.token_urlsafe(24))
        from new_ponder_site.command_center.modules import MODULES
        return render_template('ponder_voice.html',modules=MODULES,csrf=session['ponder_talk_csrf'])

    @bp.get('/api/ponder/talk')
    def status():
        owner();db=store();identifier=chat(db)
        phone=privileged('status')
        return jsonify(history=db.history(identifier),pc_online=db.online(),context=context(),
                       cloud_configured=(root/'cloud-enabled').is_file(),csrf=session.get('ponder_talk_csrf'),
                       phone_conversation_enabled=phone.get('phone_conversation_enabled',False),
                       phone_test=phone.get('phone_test',{}),recording=False,retention_days=30)

    @bp.post('/api/ponder/talk')
    def ask():
        owner(True);db=store();value=request.get_json(silent=True) or {};question=value.get('question')
        if not isinstance(question,str) or not question.strip() or len(question)>1200:abort(400)
        if not db.online() and not (root/'cloud-enabled').is_file():
            return jsonify(error='No conversational model is connected. Connect your PC worker or configure the free cloud fallback. Urgent monitoring and existing phone calls continue independently.'),503
        try:identifier=db.enqueue(chat(db),question.strip(),context())
        except ValueError as error:return jsonify(error=str(error)),429
        return jsonify(job=identifier),202

    @bp.get('/api/ponder/talk/result/<identifier>')
    def result(identifier):
        owner();db=store();value=db.result(identifier,chat(db))
        if value is None:abort(404)
        return jsonify(state=value['state'],history=db.history(chat(db)))

    @bp.post('/api/ponder/talk/clear')
    def clear():
        owner(True);db=store();db.clear(chat(db));return jsonify(cleared=True)

    @bp.post('/api/ponder/talk/attention')
    def acknowledge_attention():
        owner(True);value=request.get_json(silent=True) or {};mode=value.get('mode')
        if mode not in ('seen','snooze'):abort(400)
        path=Path('/srv/ponder-research-team/latest.json')
        if path.stat().st_size>2_000_000:abort(503)
        current=attention_signature(json.loads(path.read_text()))
        receipt={'signature':current,'at':time.time(),'acknowledged':mode=='seen','snooze_until':time.time()+7200 if mode=='snooze' else 0}
        ATTENTION_PATH.parent.mkdir(parents=True,exist_ok=True)
        temporary=ATTENTION_PATH.with_suffix('.tmp');temporary.write_text(json.dumps(receipt));temporary.chmod(0o644);temporary.replace(ATTENTION_PATH)
        return jsonify(saved=True,mode=mode,live_alerts_unchanged=True)

    @bp.post('/api/ponder/talk/revoke')
    def revoke():
        owner(True);store().revoke();return jsonify(revoked=True)

    @bp.post('/api/ponder/talk/cloud')
    def configure_cloud():
        owner(True);value=request.get_json(silent=True) or {}
        if value.get('disable') is True:
            (root/'cloud-enabled').unlink(missing_ok=True);(root/'cloud.json').unlink(missing_ok=True)
            return jsonify(enabled=False)
        key=value.get('key');model=value.get('model','openai/gpt-oss-20b')
        if value.get('consent') is not True or not isinstance(key,str) or not 20<=len(key)<=200 or any(c.isspace() for c in key):abort(400)
        if model not in ('openai/gpt-oss-20b',):abort(400)
        try:
            opener=build_opener(ProxyHandler({}),NoRedirect())
            query=Request('https://api.groq.com/openai/v1/models',headers={'Authorization':'Bearer '+key})
            with opener.open(query,timeout=8) as response:raw=response.read(200001)
            if len(raw)>200000:raise ValueError('Oversized model list')
            ids={row.get('id') for row in json.loads(raw).get('data',[]) if isinstance(row,dict)}
            if model not in ids:return jsonify(error='Selected model is not available to this key. Choose another listed model.'),400
        except Exception:return jsonify(error='Provider key could not be verified. No settings saved.'),400
        root.mkdir(parents=True,exist_ok=True)
        temporary=root/'cloud.tmp';temporary.write_text(json.dumps({'provider':'groq','key':key,'model':model,'owner_consented':True}))
        temporary.chmod(0o640);temporary.replace(root/'cloud.json')
        (root/'cloud-enabled').touch(mode=0o640)
        return jsonify(enabled=True,provider='groq',model=model)

    @bp.post('/api/ponder/talk/account/credentials')
    def repair_account_credentials():
        owner(True);value=request.get_json(silent=True) or {}
        return jsonify(privileged('repair-account',value))

    @bp.post('/api/ponder/talk/worker.zip')
    def pair():
        owner(True);db=store();token=db.pair();buffer=io.BytesIO()
        source=Path(__file__).resolve().parents[1]
        with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
            for path,name in [(source/'deployment/windows/ponder-conversation/worker.py','worker.py'),
                              (source/'deployment/windows/ponder-conversation/Start-Ponder-Voice.ps1','Start-Ponder-Voice.ps1'),
                              (source/'ponder_conversation/model.py','ponder_conversation/model.py'),
                              (source/'ponder_conversation/__init__.py','ponder_conversation/__init__.py')]:archive.write(path,name)
            archive.writestr('worker.json',json.dumps({'token':token,'model':None}))
            archive.writestr('README.txt','Private paired Ponder conversational worker. Keep this folder private. Requires Python and an existing local Ollama model. Set model in worker.json, enable disable_ollama_cloud in ~/.ollama/server.json and restart Ollama, then run Start-Ponder-Voice.ps1. This worker makes outbound HTTPS requests only; no inbound port is exposed. It cannot execute commands or place trades. Revoke worker access on the voice page if the folder is lost. The package does not install itself on your disconnected PC.\n')
        buffer.seek(0)
        return send_file(buffer,as_attachment=True,download_name='Ponder-Conversation-PC-PRIVATE.zip',mimetype='application/zip')

    @bp.post('/api/ponder/talk/phone/test')
    def test_phone():
        owner(True);value=request.get_json(silent=True) or {}
        if value.get('confirm') is not True or value.get('accept_usage') is not True:abort(400)
        return jsonify(privileged('phone-test',value)),202

    @bp.post('/api/ponder/talk/phone/enable')
    def enable_phone():
        owner(True);value=request.get_json(silent=True) or {}
        return jsonify(privileged('phone-enable',value))

    @bp.post('/api/ponder/talk/worker/claim')
    def worker_claim():
        db=store();digest=device(db)
        if request.content_length and request.content_length>100:abort(413)
        job=db.claim(digest)
        return jsonify(job=job)

    @bp.post('/api/ponder/talk/worker/result')
    def worker_result():
        db=store();digest=device(db)
        if request.content_length is None or request.content_length>9000:abort(413)
        value=request.get_json(silent=True) or {}
        if value.get('error')=='LOCAL_MODEL_UNAVAILABLE':
            accepted=db.release_failed_local(value.get('id'),value.get('lease'),digest)
            return jsonify(accepted=accepted),200 if accepted else 409
        try:accepted=db.complete(value.get('id'),value.get('lease'),digest,value.get('answer'),'local_pc_model')
        except ValueError:abort(400)
        return jsonify(accepted=accepted),200 if accepted else 409

    @bp.route('/voice/phone/<token>',methods=['POST'])
    def phone_turn(token):
        # Expiring per-call capability plus provider CallSid; never a general anonymous chat API.
        if request.content_length is None or request.content_length>12000:abort(413)
        db=store();record=db.phone(token,request.form.get('CallSid',''))
        if not record:abort(403)
        callback=ORIGIN+'/voice/phone/'+token
        try:turn=int(request.args.get('turn','0'));wait=int(request.args.get('wait','0'))
        except ValueError:abort(400)
        if not 0<=turn<5 or not 0<=wait<=12:abort(400)
        question=(request.form.get('SpeechResult') or request.form.get('Digits') or '')[:1200]
        if question.lower().strip() in ('goodbye','stop','hang up','9'):
            return Response(document('Goodbye. No trading actions were applied.'),mimetype='application/xml')
        jobid=request.args.get('job')
        if jobid:
            result=db.result(jobid,record['chat'])
            if result is None:abort(403)
            if result['state']=='done':
                answers=[r for r in db.history(record['chat']) if r['role']=='assistant']
                text=answers[-1]['text'] if answers else 'The answer is unavailable.'
                return Response(document(text,callback,turn+1),mimetype='application/xml')
            if wait<12 and result['state']!='expired':
                target=callback+'?turn='+str(turn)+'&wait='+str(wait+1)+'&job='+jobid
                return Response(document('',wait=target),mimetype='application/xml')
            with db.connect() as connection:connection.execute("UPDATE jobs SET state='expired',lease=NULL WHERE id=? AND chat=?",(jobid,record['chat']))
            return Response(document('The conversational model did not answer in time. '+fallback(record['incident'],'',context()),callback,turn+1),mimetype='application/xml')
        if not question:
            return Response(document('I did not receive a question. '+EXPLANATIONS.get(record['incident'],('Please check Ponder.',''))[0],callback,turn),mimetype='application/xml')
        # Idempotency: repeated provider delivery does not enqueue the same turn twice.
        with db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            previous=connection.execute('SELECT job FROM phone_turns WHERE phone=? AND turn=?',(record['hash'],turn)).fetchone()
            if not previous:
                if turn!=record['turns']:abort(409)
                connection.execute('UPDATE phone SET turns=turns+1 WHERE hash=?',(record['hash'],))
                connection.execute('INSERT INTO phone_turns VALUES (?,?,NULL)',(record['hash'],turn))
        if previous and previous['job']:jobid=previous['job']
        elif previous:return Response(document(fallback(record['incident'],question,context()),callback,turn+1),mimetype='application/xml')
        elif db.online() or (root/'cloud-enabled').is_file():
            try:
                facts=context();facts['phone_incident']=record['incident']
                jobid=db.enqueue(record['chat'],question,facts)
            except ValueError:jobid=None
            if jobid:
                with db.connect() as connection:connection.execute('UPDATE phone_turns SET job=? WHERE phone=? AND turn=?',(jobid,record['hash'],turn))
        if jobid:
            target=callback+'?turn='+str(turn)+'&wait=1&job='+jobid
            return Response(document('',wait=target),mimetype='application/xml')
        return Response(document(fallback(record['incident'],question,context()),callback,turn+1),mimetype='application/xml')

    app.register_blueprint(bp)
