import json
from pathlib import Path
import re


def dispatch(message, root='/srv/ponder-research-data'):
    folder = Path(root)
    if not isinstance(message, dict):
        raise ValueError('Invalid data request')
    manifest = json.loads((folder / 'manifest.json').read_text())
    if message == {'operation': 'manifest'}:
        return {'ok': True, 'manifest': manifest}
    if set(message) != {'operation', 'id', 'page'} or message['operation'] != 'dataset':
        raise ValueError('Data operation not allowed')
    identifier, page = message['id'], message['page']
    if not isinstance(identifier, str) or not re.fullmatch('[a-f0-9]{64}', identifier) or type(page) is not int:
        raise ValueError('Invalid dataset/page')
    item = next((item for item in manifest['datasets'] if item['id'] == identifier), None)
    if not item or not 0 <= page < item['pages']:
        raise ValueError('Dataset/page not published')
    path = folder / (identifier + '.json')
    if path.stat().st_size > 2_000_000:
        raise ValueError('Dataset too large')
    dataset = json.loads(path.read_text())
    return {'ok': True, 'id': identifier, 'page': page, 'metadata': dataset['metadata'], 'bars': dataset['bars'][page * 200:(page + 1) * 200]}
