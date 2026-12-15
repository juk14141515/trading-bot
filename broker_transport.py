"""Bounded request policy for the verified legacy Alpaca REST client."""
import requests
from requests.adapters import HTTPAdapter


def harden_transport(client):
    if getattr(client, '_retry', None) != 0:
        raise RuntimeError('Broker SDK retries must be disabled')
    session = getattr(client, '_session', None)
    if not isinstance(session, requests.Session):
        raise RuntimeError('Unexpected broker transport; refuse startup')
    session.trust_env = False
    session.mount('https://', HTTPAdapter(max_retries=0))
    original = session.request
    def bounded_request(method, url, **kwargs):
        kwargs['timeout'] = (3, 8)
        kwargs['allow_redirects'] = False
        return original(method, url, **kwargs)
    session.request = bounded_request
    return client
