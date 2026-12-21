"""Bounded notification transport; never logs destinations or response bodies."""
import json
import re
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def result(status, http_status=None):
    return {'status': status, 'http_status': http_status, 'device_receipt': 'unconfirmed'}


def publish(url, data, headers, channel, opener=None):
    opener = opener or build_opener(ProxyHandler({}), NoRedirect())
    headers = {**headers, 'User-Agent': 'DiscordBot (https://ponderinvestai.com, 1.0)'}
    request = Request(url, data=data, headers=headers, method='POST')
    try:
        with opener.open(request, timeout=8) as response:
            status = response.status
            raw = response.read(65537)
            if status not in range(200, 300) or len(raw) > 65536:
                return result('unconfirmed', status)
            acknowledgement = json.loads(raw)
            accepted = isinstance(acknowledgement, dict) and isinstance(acknowledgement.get('id'), str) and bool(acknowledgement['id'])
            if channel == 'ntfy':
                accepted = accepted and acknowledgement.get('event') == 'message'
            else:
                accepted = accepted and status == 200
            return result('server_accepted' if accepted else 'unconfirmed', status)
    except HTTPError as error:
        return result('rate_limited' if error.code == 429 else 'rejected', error.code)
    except (OSError, ValueError, TypeError):
        return result('unconfirmed')


def send_ntfy(topic, title, message, opener=None):
    if not isinstance(topic, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', topic):
        return result('not_configured')
    if any(character in title for character in ('\r', '\n')):
        return result('invalid_message')
    return publish('https://ntfy.sh/' + topic, message.encode('utf-8'), {'Title': title, 'Priority': 'default'}, 'ntfy', opener)


def send_discord(webhook, title, message, opener=None):
    try:
        parsed = urlsplit(webhook or '')
        valid = parsed.scheme == 'https' and parsed.hostname in ('discord.com', 'discordapp.com') and parsed.port is None and parsed.username is None and not parsed.fragment and re.fullmatch(r'/api/webhooks/[0-9]+/[A-Za-z0-9_-]+', parsed.path)
        if not valid:
            return result('not_configured')
        query = [(key, value) for key, value in parse_qsl(parsed.query) if key != 'wait'] + [('wait', 'true')]
        target = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ''))
    except (TypeError, ValueError):
        return result('not_configured')
    content = title + '\n' + message
    if len(content) > 2000:
        return result('invalid_message')
    payload = json.dumps({'content': content, 'allowed_mentions': {'parse': []}}).encode('utf-8')
    return publish(target, payload, {'Content-Type': 'application/json'}, 'discord', opener)
