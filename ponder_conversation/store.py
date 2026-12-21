import hashlib
import json
import os
from pathlib import Path
import secrets
import re
import sqlite3
import time


class Store:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS devices (hash TEXT PRIMARY KEY, seen REAL DEFAULT 0, revoked INTEGER DEFAULT 0);
              CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, created REAL);
              CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, chat TEXT, role TEXT, text TEXT, at REAL, source TEXT);
              CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, chat TEXT, payload TEXT, at REAL, state TEXT DEFAULT 'queued', lease TEXT, until REAL, device TEXT);
              CREATE TABLE IF NOT EXISTS phone (hash TEXT PRIMARY KEY, chat TEXT, incident TEXT, expires REAL, sid TEXT, turns INTEGER DEFAULT 0);
              CREATE TABLE IF NOT EXISTS phone_turns (phone TEXT, turn INTEGER, job TEXT, PRIMARY KEY(phone,turn));
            ''')
        if self.path.stat().st_uid==os.geteuid():os.chmod(self.path,0o660)

    def connect(self):
        db=sqlite3.connect(self.path,timeout=3);db.row_factory=sqlite3.Row
        return db

    @staticmethod
    def digest(token):return hashlib.sha256(token.encode()).hexdigest()

    def new_chat(self):
        identifier=secrets.token_urlsafe(24)
        with self.connect() as db:db.execute('INSERT INTO chats VALUES (?,?)',(identifier,time.time()))
        return identifier

    def owner_chat(self):
        # The existing dashboard has one configured owner account. Persist its
        # conversation across browser sessions and verified owner phone calls.
        identifier='owner-conversation-v1'
        with self.connect() as db:db.execute('INSERT OR IGNORE INTO chats VALUES (?,?)',(identifier,time.time()))
        return identifier

    def pair(self):
        token=secrets.token_urlsafe(32)
        with self.connect() as db:db.execute('INSERT INTO devices(hash) VALUES (?)',(self.digest(token),))
        return token

    def device(self,token):
        if not isinstance(token,str) or len(token)!=43:return None
        digest=self.digest(token)
        with self.connect() as db:
            row=db.execute('SELECT * FROM devices WHERE hash=? AND revoked=0',(digest,)).fetchone()
            if not row:return None
            db.execute('UPDATE devices SET seen=? WHERE hash=?',(time.time(),digest))
        return digest

    def online(self,now=None):
        now=time.time() if now is None else now
        with self.connect() as db:return bool(db.execute('SELECT 1 FROM devices WHERE revoked=0 AND seen>?',(now-45,)).fetchone())

    def revoke(self):
        with self.connect() as db:db.execute('UPDATE devices SET revoked=1')

    def history(self,chat):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT role,text,at,source FROM messages WHERE chat=? ORDER BY id DESC LIMIT 20',(chat,)).fetchall()][::-1]

    def enqueue(self,chat,question,context,now=None):
        now=time.time() if now is None else now
        if re.search(r'gsk_[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|https://discord(?:app)?\.com/api/webhooks/',question):
            raise ValueError('Keep credentials out of conversation. Use the private setup form instead.')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM jobs WHERE chat=? AND state IN ('queued','running','fallback') AND at>?",(chat,now-100)).fetchone():raise ValueError('An answer is already pending')
            if db.execute("SELECT count(*) FROM jobs WHERE at>?",(now-3600,)).fetchone()[0]>=40:raise ValueError('Hourly conversation limit reached')
            if db.execute('SELECT count(*) FROM messages WHERE at>?',(now-86400,)).fetchone()[0]>=300:raise ValueError('Daily conversation limit reached')
            identifier=secrets.token_urlsafe(24)
            history=self.history(chat)[-10:]
            payload={'question':question[:1200],'context':context,'history':history}
            db.execute('INSERT INTO messages(chat,role,text,at,source) VALUES (?,?,?,?,?)',(chat,'user',question[:1200],now,'owner'))
            db.execute('INSERT INTO jobs(id,chat,payload,at) VALUES (?,?,?,?)',(identifier,chat,json.dumps(payload),now))
            db.execute('DELETE FROM messages WHERE at<?',(now-30*86400,))
            db.execute('DELETE FROM jobs WHERE at<?',(now-86400,))
        return identifier

    def claim(self,device,now=None,cloud=False):
        now=time.time() if now is None else now
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE jobs SET state='queued',lease=NULL WHERE state='running' AND until<?",(now,))
            cutoff=now-5 if cloud and self.online(now) else now
            # Cloud remains available if a local worker disappears mid-request.
            states="('queued','fallback')" if cloud else "('queued')"
            row=db.execute("SELECT * FROM jobs WHERE state IN "+states+" AND at<=? AND at>? ORDER BY at LIMIT 1",(cutoff,now-90)).fetchone()
            if not row:return None
            lease=secrets.token_urlsafe(24)
            db.execute("UPDATE jobs SET state='running',lease=?,until=?,device=? WHERE id=?",(lease,now+45,device,row['id']))
            return {'id':row['id'],'lease':lease,'payload':json.loads(row['payload'])}

    def complete(self,identifier,lease,device,text,source):
        if not isinstance(text,str) or not text.strip() or len(text)>5000:raise ValueError('Invalid answer')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM jobs WHERE id=? AND lease=? AND device=? AND state='running' AND until>?",(identifier,lease,device,time.time())).fetchone()
            if not row:return False
            if device!='cloud' and not db.execute('SELECT 1 FROM devices WHERE hash=? AND revoked=0',(device,)).fetchone():return False
            db.execute('INSERT INTO messages(chat,role,text,at,source) VALUES (?,?,?,?,?)',(row['chat'],'assistant',text[:5000],time.time(),source))
            db.execute("UPDATE jobs SET state='done' WHERE id=?",(identifier,))
            return True

    def release_failed_local(self,identifier,lease,device):
        with self.connect() as db:
            result=db.execute("UPDATE jobs SET state='fallback',lease=NULL WHERE id=? AND lease=? AND device=? AND state='running'",(identifier,lease,device))
            return result.rowcount==1

    def result(self,identifier,chat):
        with self.connect() as db:
            row=db.execute('SELECT state,at FROM jobs WHERE id=? AND chat=?',(identifier,chat)).fetchone()
            if not row:return None
            value=dict(row)
            if value['state']!='done' and time.time()-value['at']>90:value['state']='expired'
            return value

    def clear(self,chat):
        with self.connect() as db:
            db.execute('DELETE FROM jobs WHERE chat=?',(chat,));db.execute('DELETE FROM messages WHERE chat=?',(chat,))

    def prepare_phone(self,incident):
        token=secrets.token_urlsafe(32);chat=self.owner_chat()
        with self.connect() as db:
            db.execute('DELETE FROM phone WHERE expires<?',(time.time()-86400,))
            db.execute('INSERT INTO phone(hash,chat,incident,expires) VALUES (?,?,?,?)',(self.digest(token),chat,incident,time.time()+300))
        return token

    def bind_phone(self,token,sid):
        with self.connect() as db:db.execute('UPDATE phone SET sid=? WHERE hash=?',(sid,self.digest(token)))

    def phone(self,token,sid):
        if not isinstance(token,str) or len(token)!=43 or not isinstance(sid,str):return None
        with self.connect() as db:row=db.execute('SELECT * FROM phone WHERE hash=? AND expires>?',(self.digest(token),time.time())).fetchone()
        if not row or not row['sid'] or not secrets.compare_digest(row['sid'],sid):return None
        return dict(row)
