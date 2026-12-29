"""Narrow owner controls run through the server's existing ubuntu sudo access.

No arbitrary commands, paths, destinations or credential disclosure are supported.
"""
import json
from pathlib import Path
import subprocess
import sys
import time

PHONE=Path('/var/lib/ponder-voice')


def deactivate_observer_injection(path=Path('/etc/systemd/system/ponder-account-observer.service.d/90-injected-live-credential.conf')):
    """A successful private dedicated-key repair switches off temporary reuse."""
    if not path.exists():return False
    if path.is_symlink() or not path.is_file():raise ValueError('Unexpected observer override')
    path.unlink()
    subprocess.run(['/usr/bin/systemctl','daemon-reload'],check=True,timeout=4)
    return True


def control(action,value):
    target=PHONE/'conversation-enabled'
    if action=='status':
        try:proof=json.loads((PHONE/'conversation-test.json').read_text())
        except (OSError,ValueError):proof={}
        return {'phone_conversation_enabled':target.is_file(),
                'phone_test':{k:proof.get(k) for k in ('at','outcome','device_receipt')}}
    if action=='phone-test':
        if value.get('confirm') is not True or value.get('accept_usage') is not True:raise ValueError('Usage confirmation required')
        subprocess.run(['/usr/bin/systemctl','start','--no-block','ponder-conversation-test.service'],check=True,timeout=4)
        return {'requested':True,'device_receipt':'unconfirmed'}
    if action=='phone-enable':
        if value.get('disable') is True:target.unlink(missing_ok=True);return {'enabled':False}
        proof=json.loads((PHONE/'conversation-test.json').read_text())
        if value.get('heard_test') is not True or proof.get('outcome')!='provider_accepted' or not 0<=time.time()-proof.get('at',0)<=86400:raise ValueError('Confirm an answered recent test before enabling')
        target.touch(mode=0o600);return {'enabled':True}
    if action=='repair-account':
        key,secret=value.get('key'),value.get('secret')
        if value.get('dedicated_observer_key') is not True or any(not isinstance(v,str) or not 8<=len(v)<=200 or any(c.isspace() for c in v) for v in (key,secret)):raise ValueError('Dedicated observer credentials required')
        # Installed root-owned copy of the GET-only observer client.
        from observer_accounts import ReadOnlyAlpaca,account_reference
        profile=json.loads(Path('/home/ubuntu/trading-bot/transition_state/account.json').read_text())
        if profile.get('mode')!='live_observe' or not profile.get('expected_account_ref'):raise ValueError('Pinned observer profile required')
        account=ReadOnlyAlpaca('live_observe',{'PONDER_LIVE_DATA_KEY_ID':key,'PONDER_LIVE_DATA_SECRET_KEY':secret}).get('account')
        if account_reference(account.get('id'))!=profile['expected_account_ref']:raise ValueError('Account identity mismatch')
        path=Path('/etc/ponder-transition/live-data.env')
        if path.exists():
            backup=path.parent/'credential-recovery';backup.mkdir(mode=0o700,exist_ok=True)
            saved=backup/(str(time.time_ns())+'.env');saved.write_bytes(path.read_bytes());saved.chmod(0o600)
        temporary=path.with_suffix('.tmp');temporary.write_text('PONDER_LIVE_DATA_KEY_ID='+json.dumps(key)+'\nPONDER_LIVE_DATA_SECRET_KEY='+json.dumps(secret)+'\n');temporary.chmod(0o600);temporary.replace(path)
        deactivate_observer_injection()
        subprocess.run(['/usr/bin/systemctl','start','--no-block','ponder-account-observer.service'],check=True,timeout=4)
        return {'saved':True,'account_identity_verified':True,'execution_enabled':False}
    raise ValueError('Unsupported owner control')


if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    try:
        raw=sys.stdin.buffer.read(12001)
        if len(raw)>12000:raise ValueError('Oversized request')
        value=json.loads(raw or b'{}')
        if not isinstance(value,dict) or len(sys.argv)!=2:raise ValueError('Invalid request')
        result=control(sys.argv[1],value)
        print(json.dumps(result))
    except Exception:
        print(json.dumps({'error':'Owner control could not be verified or completed. Existing secrets were not disclosed.'}));raise SystemExit(1)
