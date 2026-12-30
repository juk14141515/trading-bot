"""Versioned caching for public code assets; private observations remain uncached."""
import gzip,re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode
from flask import request

ROOT=Path(__file__).parent
ASSETS={'/static/':ROOT/'static','/command/static/':ROOT/'command_center/static','/live-ui/':ROOT/'live_ui/static'}
CODE={'.css','.js','.woff','.woff2','.ttf','.ico','.png','.svg'}
URL=re.compile(r'((?:src|href)=["\'])(/(?:static|command/static|live-ui)/[^"\'<>]+)(["\'])')

def asset(path):
    if not isinstance(path,str):return None
    for prefix,root in ASSETS.items():
        if path.startswith(prefix):
            try:
                candidate=(root/path[len(prefix):]).resolve()
                if not candidate.is_relative_to(root.resolve()) or candidate.suffix.lower() not in CODE:return None
                info=candidate.stat()
                if not candidate.is_file() or info.st_size>2_000_000:return None
                return candidate,f'{info.st_mtime_ns:x}-{info.st_size:x}'
            except (OSError,ValueError):return None
    return None

def public_code_request():
    return request.endpoint in ('static','command_center.static','live_proxy.static') and asset(request.path) is not None

def version_assets(html):
    def replace(match):
        parts=urlsplit(match[2]);found=asset(parts.path)
        if found is None:return match[0]
        query=[(k,v) for k,v in parse_qsl(parts.query,keep_blank_values=True) if k!='pv'];query.append(('pv',found[1]))
        return match[1]+urlunsplit(('', '',parts.path,urlencode(query),parts.fragment))+match[3]
    return URL.sub(replace,html)

@lru_cache(maxsize=24)
def compressed(path,version):
    raw=Path(path).read_bytes()
    return gzip.compress(raw,compresslevel=4,mtime=0)

def set_body(response,data):
    old=response.response
    response.direct_passthrough=False;response.set_data(data)
    close=getattr(old,'close',None)
    if close:close()

def asset_response(response):
    """Apply only to successful public static code/image responses, never JSON/forms."""
    if response.status_code not in (200,304) or request.endpoint not in ('static','command_center.static','live_proxy.static'):return False
    found=asset(request.path)
    if found is None:return False
    path,version=found
    response.headers['Cache-Control']=('public, max-age=31536000, immutable' if request.args.get('pv')==version
                                       else 'public, max-age=0, must-revalidate')
    # Binary images/fonts already compress themselves. Never compress private API data.
    if path.suffix not in ('.css','.js'):return True
    response.vary.add('Accept-Encoding')
    # Respect q=0 and content-negotiation; don't alter range or existing encodings.
    if request.accept_encodings['gzip']<=0 or response.headers.get('Content-Encoding') or request.headers.get('Range'):return True
    if response.status_code==304:return True
    response.headers['Content-Encoding']='gzip'
    tag,weak=response.get_etag()
    if tag:response.set_etag(tag+'-gzip',weak=weak)
    if tag and request.if_none_match.contains_weak(tag+'-gzip'):
        set_body(response,b'');response.status_code=304;return True
    if request.method=='HEAD':
        response.headers['Content-Length']=str(len(compressed(str(path),version)));return True
    set_body(response,compressed(str(path),version));return True
