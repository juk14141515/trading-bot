"""Minimal Alpaca LIVE client. Fixed hosts, no redirects, no retries, bounded size/time,
explicit allow-list of paths so a coding mistake cannot reach transfers or other APIs."""
import json, re, ssl, urllib.error, urllib.parse, urllib.request
from .config import LIVE_HOST, DATA_HOST


class BrokerError(Exception):
    pass


class UncertainOrder(BrokerError):
    """Request may or may not have reached the broker."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


ALLOWED = [
    ('GET', re.compile(r'^/v2/(account|clock|positions|orders)$')),
    ('GET', re.compile(r'^/v2/orders:by_client_order_id$')),
    ('GET', re.compile(r'^/v2/orders/[0-9a-fA-F-]{36}$')),
    ('GET', re.compile(r'^/v2/assets/[A-Z.]{1,10}$')),
    ('POST', re.compile(r'^/v2/orders$')),
    ('DELETE', re.compile(r'^/v2/orders$')),
    ('DELETE', re.compile(r'^/v2/positions$')),
    ('GET', re.compile(r'^/v2/stocks/[A-Z.]{1,10}/trades/latest$')),
    ('GET', re.compile(r'^/v2/stocks/[A-Z.]{1,10}/snapshot$')),
]


class LiveBroker:
    def __init__(self, key_id, secret, opener=None):
        self._h = {'APCA-API-KEY-ID': key_id, 'APCA-API-SECRET-KEY': secret, 'Content-Type': 'application/json'}
        self._opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    def _call(self, method, host, path, query=None, body=None, mutating=False):
        if not any(m == method and rx.match(path) for m, rx in ALLOWED):
            raise BrokerError('endpoint not allowed')
        url = host + path + ('?' + urllib.parse.urlencode(query) if query else '')
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self._h, method=method)
        try:
            with self._opener.open(req, timeout=8) as resp:
                raw = resp.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise BrokerError('oversized response')
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as e:
            detail = e.read(300).decode('utf-8', 'replace')
            if e.code in (404,):
                raise BrokerError('not found') from None
            if mutating and e.code >= 500:
                raise UncertainOrder('server error after submit') from None
            raise BrokerError(f'HTTP {e.code}: {detail}') from None
        except (OSError, ValueError):
            if mutating:
                raise UncertainOrder('network failure after submit') from None
            raise BrokerError('network failure') from None

    # reads
    def account(self): return self._call('GET', LIVE_HOST, '/v2/account')
    def clock(self): return self._call('GET', LIVE_HOST, '/v2/clock')
    def positions(self):
        r = self._call('GET', LIVE_HOST, '/v2/positions')
        if not isinstance(r, list): raise BrokerError('bad positions')
        return r
    def open_orders(self):
        r = self._call('GET', LIVE_HOST, '/v2/orders', {'status': 'open', 'limit': 500})
        if not isinstance(r, list) or len(r) >= 500: raise BrokerError('bad orders')
        return r
    def closed_orders(self, limit=200):
        r = self._call('GET', LIVE_HOST, '/v2/orders', {'status': 'closed', 'limit': limit, 'nested': 'true', 'direction': 'desc'})
        if not isinstance(r, list): raise BrokerError('bad orders')
        return r
    def order_by_client_id(self, cid):
        return self._call('GET', LIVE_HOST, '/v2/orders:by_client_order_id', {'client_order_id': cid})
    def order_by_id(self, order_id):
        if not re.fullmatch(r'[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}', str(order_id)):
            raise BrokerError('invalid order identity')
        return self._call('GET', LIVE_HOST, '/v2/orders/' + str(order_id), {'nested': 'true'})

    def asset(self, symbol): return self._call('GET', LIVE_HOST, f'/v2/assets/{symbol}')
    def latest_trade(self, symbol):
        r = self._call('GET', DATA_HOST, f'/v2/stocks/{symbol}/trades/latest', {'feed': 'iex'})
        return r['trade']

    def snapshot(self, symbol):
        return self._call('GET', DATA_HOST, f'/v2/stocks/{symbol}/snapshot', {'feed': 'iex'})

    # writes (only these four are used)
    def submit_order(self, payload):
        return self._call('POST', LIVE_HOST, '/v2/orders', body=payload, mutating=True)
    def cancel_all_orders(self):
        return self._call('DELETE', LIVE_HOST, '/v2/orders', mutating=True)
    def close_all_positions(self):
        return self._call('DELETE', LIVE_HOST, '/v2/positions', {'cancel_orders': 'true'}, mutating=True)
