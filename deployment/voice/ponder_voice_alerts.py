"""Twilio call transport for confirmed critical incidents."""
import base64
from contextlib import closing
import json
import re
import sqlite3
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from xml.etree.ElementTree import Element, SubElement, tostring

from ponder_voice_guidance import spoken_test


TRIAL_TEMPLATE = 'https://webhooks.twilio.com/v1/Voice/Template/voice_text_to_speech'


MESSAGES = {
    'live_engine_down': 'Ponder alert. The live engine is down.',
    'live_engine_health_unavailable': 'Ponder alert. Live engine health is unavailable.',
    'unprotected_live_position': 'Ponder alert. Check the protection on your live position.',
    'manual_test': 'This is a Ponder test call. There is no active incident.',
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class VoiceAlerts:
    def __init__(self, account, key, secret, caller, recipient, database, opener=None):
        if not re.fullmatch('AC[0-9a-fA-F]{32}', account) or not re.fullmatch('SK[0-9a-fA-F]{32}', key):
            raise ValueError('Invalid Twilio account or key identifier')
        if not re.fullmatch(r'[!-~]{16,128}', secret):
            raise ValueError('Invalid Twilio key secret')
        if any(not re.fullmatch(r'\+[1-9][0-9]{7,14}', number) for number in (caller, recipient)):
            raise ValueError('Use E.164 numbers for caller and recipient')
        self.url = f'https://api.twilio.com/2010-04-01/Accounts/{account}/Calls.json'
        self.auth = 'Basic ' + base64.b64encode(f'{key}:{secret}'.encode()).decode('ascii')
        self.caller, self.recipient, self.database = caller, recipient, database
        self.opener = opener if opener is not None else build_opener(ProxyHandler({}), NoRedirect())

    def claim(self, incident_id, now):
        with closing(sqlite3.connect(self.database, timeout=2)) as connection, connection:
            connection.execute('CREATE TABLE IF NOT EXISTS calls (incident TEXT PRIMARY KEY, attempted_at REAL)')
            connection.execute('BEGIN IMMEDIATE')
            if connection.execute('SELECT 1 FROM calls WHERE incident=? OR attempted_at>? LIMIT 1',
                                  (incident_id, now - 1800)).fetchone():
                return False
            connection.execute('INSERT INTO calls VALUES (?, ?)', (incident_id, now))
        return True

    def call_once(self, incident_id, kind, now):
        if not re.fullmatch('[A-Za-z0-9_-]{1,100}', incident_id) or kind not in MESSAGES:
            raise ValueError('A confirmed critical incident is required')
        if not self.claim(incident_id, now):
            return 'suppressed'
        document = Element('Response')
        SubElement(document, 'Say').text = MESSAGES[kind] + ' Open your Ponder dashboard to review.'
        body = urlencode({'From': self.caller, 'To': self.recipient,
                          'Twiml': tostring(document, encoding='unicode'),
                          'Record': 'false', 'Timeout': '20', 'TimeLimit': '30'}).encode()
        return self.send(body)

    def trial_test(self, now):
        return self.trial_call('trial-template-test-' + str(int(now)), now)

    def speech_test(self, now):
        if not self.claim('trial-speech-test-' + str(int(now)), now):
            return 'suppressed'
        body = urlencode({'From': self.caller, 'To': self.recipient, 'Twiml': spoken_test()}).encode()
        return self.send(body)

    def trial_call(self, incident_id, now):
        if not re.fullmatch('[A-Za-z0-9_-]{1,100}', incident_id):
            raise ValueError('Invalid trial call incident identity')
        if not self.claim(incident_id, now):
            return 'suppressed'
        body = urlencode({'From': self.caller, 'To': self.recipient, 'Url': TRIAL_TEMPLATE}).encode()
        return self.send(body)

    def send(self, body):
        request = Request(self.url, body, {'Authorization': self.auth,
                          'Content-Type': 'application/x-www-form-urlencoded'}, method='POST')
        try:
            with self.opener.open(request, timeout=8) as response:
                data = json.loads(response.read(65536))
                if response.status == 201 and re.fullmatch('CA[0-9a-fA-F]{32}', str(data.get('sid', ''))):
                    self.last_sid = data['sid']
                    return 'provider_accepted'
        except HTTPError as error:
            if 400 <= error.code < 500 and error.code != 408:
                try:
                    code = json.loads(error.read(8192)).get('code')
                except (OSError, ValueError, AttributeError):
                    code = None
                if type(code) is int and 10000 <= code <= 999999:
                    return f'provider_rejected:{code}'
                return f'provider_http:{error.code}'
            return 'delivery_unknown'
        except (URLError, OSError, ValueError, AttributeError):
            return 'delivery_unknown'
        return 'delivery_unknown'
