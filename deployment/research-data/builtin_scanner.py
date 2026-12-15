import ast
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace


SOURCE = Path('/home/ubuntu/trading-bot/market_scanner_v2.py')
SOURCE_HASH = '38f33f3f7c136ed1ca7a24d630cc1b8c91c77ad9354e0973d43c059d5bf16d9c'


def load_rules(download, source=SOURCE, expected_hash=SOURCE_HASH):
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ValueError('Scanner source changed; review required before research reuse')
    import pandas as pd
    parsed = ast.parse(raw)
    constants = {'SYMBOLS', 'DAYS_BACK', 'INTERVAL', 'MIN_PRICE', 'MIN_AVG_VOLUME'}
    functions = {'flatten', 'score_symbol'}
    selected = []
    for node in parsed.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id in constants:
            ast.literal_eval(node.value)
            selected.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in functions:
            selected.append(node)
    namespace = {'pd': pd, 'yf': SimpleNamespace(download=download), 'datetime': datetime, 'timedelta': timedelta}
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(source), 'exec'), namespace)
    if not constants.union(functions).issubset(namespace):
        raise ValueError('Reviewed scanner interface incomplete')
    return namespace


def scan(store, datasets, asof):
    import pandas as pd
    by_symbol = {item['symbol']: item for item in datasets}

    def download(symbol, start, end, interval, **options):
        if symbol not in by_symbol or interval != '1d':
            return pd.DataFrame()
        identifier = by_symbol[symbol]['id']
        if len(identifier) != 64 or any(character not in '0123456789abcdef' for character in identifier):
            raise ValueError('Invalid scanner dataset ID')
        raw = (store / (identifier + '.json')).read_bytes()
        if hashlib.sha256(raw).hexdigest() != identifier:
            raise ValueError('Scanner dataset digest mismatch')
        payload = json.loads(raw)
        bars = [bar for bar in payload['bars'] if start <= bar['timestamp'][:10] < end and bar['timestamp'][:10] <= asof]
        return pd.DataFrame([{'Open': bar['open'], 'High': bar['high'], 'Low': bar['low'],
                              'Close': bar['close'], 'Volume': bar['volume']} for bar in bars])

    rules = load_rules(download)
    universe = rules['SYMBOLS']
    covered = [symbol for symbol in universe if symbol in by_symbol]
    ranked = []
    for symbol in covered:
        result = rules['score_symbol'](symbol)
        if result:
            ranked.append(result)
    ranked.sort(key=lambda item: (-item['final_score'], item['symbol']))
    return {'status': 'ready: partial universe coverage', 'source': 'market_scanner_v2.py', 'source_hash': SOURCE_HASH,
            'asof': asof, 'universe_size': len(universe), 'covered_symbols': covered,
            'missing_symbols': [symbol for symbol in universe if symbol not in covered], 'ranked': ranked,
            'method': 'Actual hash-pinned Ponder scoring functions on completed Alpaca daily bars. No original scanner main, network downloader or bot-facing output files invoked.',
            'limitations': 'Partial universe; Alpaca split adjustment differs from the original Yahoo auto-adjusted backend. Descriptive current scan, not historical strategy replay or calibrated profitability.'}
