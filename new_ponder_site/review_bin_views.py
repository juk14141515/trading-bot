"""Owner-only review workflow. No live-control or broker integration."""
import secrets,time
from pathlib import Path
from flask import jsonify,redirect,request,session
from research_review_bin import Bin,save

ORIGIN='https://dashboard.ponderinvestai.com'

def register(app,state=Path('/var/lib/ponder-review-bin'),publish=Path('/srv/ponder-review-bin')):
    @app.get('/command/inbox')
    def review_bin_alias():
        if session.get('authenticated') is not True:return redirect('/login')
        return redirect('/command/learning#review-bin')

    @app.get('/api/research/review-bin')
    def review_bin_get():
        if session.get('authenticated') is not True:return jsonify(error='Sign in required'),401
        if not (state/'review.sqlite3').is_file():return jsonify(error='Review collection pending'),503
        db=Bin(state/'review.sqlite3')
        try:
            offset=request.args.get('offset','0')
            if not offset.isdecimal():return jsonify(error='Invalid review page'),400
            value=db.report(time.time(),int(offset));response=jsonify(value);response.headers['Cache-Control']='private, no-store';return response
        except ValueError:return jsonify(error='Invalid review page'),400
        finally:db.close()

    @app.post('/api/research/review-bin/<identity>')
    def review_bin_action(identity):
        if session.get('authenticated') is not True:return jsonify(error='Sign in required'),401
        token=session.get('review_bin_csrf')
        if request.headers.get('Origin')!=ORIGIN or not token or not secrets.compare_digest(request.headers.get('X-Ponder-CSRF',''),token):return jsonify(error='Refresh the review page before making changes'),403
        if request.content_length is None or request.content_length>3000:return jsonify(error='Review request exceeds size limit'),413
        value=request.get_json(silent=True)
        if not isinstance(value,dict):return jsonify(error='JSON review action required'),400
        if not (state/'review.sqlite3').is_file():return jsonify(error='Review collection pending'),503
        db=Bin(state/'review.sqlite3')
        try:
            db.action(identity,value.get('action'),time.time(),value.get('note',''),value.get('hours',4))
            report=db.report(time.time());save(publish/'latest.json',report)
            return jsonify(ok=True,counts=report['counts'],execution_enabled=False,message='Review workflow updated. Live trading controls were not changed.')
        except ValueError as error:return jsonify(error=str(error)),400
        finally:db.close()
