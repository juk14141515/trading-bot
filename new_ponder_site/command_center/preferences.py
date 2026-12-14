import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .modules import MODULES
from .layout_schema import reconcile


def defaults():
    return {'version': 1, 'active': 'Default', 'layouts': {'Default': {profile:
        {'density': 'comfortable', 'interval': 15000, 'pages': {module['id']:
         {'order': module['panels'], 'hidden': []} for module in MODULES}}
        for profile in ('desktop', 'tablet', 'phone')}}}


def validate(payload):
    if not isinstance(payload, dict) or set(payload) != {'version', 'active', 'layouts'} or payload['version'] != 1:
        raise ValueError('Invalid layout settings')
    layouts = payload['layouts']
    if not isinstance(layouts, dict) or not 1 <= len(layouts) <= 8 or payload['active'] not in layouts:
        raise ValueError('Choose one of up to eight named layouts')
    for name, profiles in layouts.items():
        if not isinstance(name, str) or not 1 <= len(name) <= 40 or not isinstance(profiles, dict) or set(profiles) != {'desktop', 'tablet', 'phone'}:
            raise ValueError('Invalid layout or device profiles')
        for profile in profiles.values():
            if set(profile) != {'density', 'interval', 'pages'} or profile['density'] not in ('comfortable', 'compact') or type(profile['interval']) is not int or profile['interval'] not in (15000, 30000, 60000):
                raise ValueError('Invalid display preferences')
            if set(profile['pages']) != {module['id'] for module in MODULES}:
                raise ValueError('Invalid workspace preferences')
            for module in MODULES:
                page = profile['pages'][module['id']]
                if not {'order', 'hidden'} <= set(page) or not set(page) <= {'order', 'hidden', 'geometry'} or not isinstance(page['order'], list) or not isinstance(page['hidden'], list):
                    raise ValueError('Invalid panel settings')
                if len(page['order']) != len(module['panels']) or set(page['order']) != set(module['panels']) or not set(page['hidden']) <= set(module['panels']):
                    raise ValueError('Invalid panel order or visibility')
                geometry = page.get('geometry', {})
                if not isinstance(geometry, dict) or not set(geometry) <= set(module['panels']):
                    raise ValueError('Invalid panel geometry')
                for box in geometry.values():
                    if not isinstance(box, dict) or set(box) != {'x', 'y', 'w', 'h'}:
                        raise ValueError('Invalid panel dimensions')
                    if any(type(value) is not int for value in box.values()):
                        raise ValueError('Panel dimensions must be integers')
                    if not (0 <= box['x'] <= 11 and 0 <= box['y'] <= 1000 and
                            1 <= box['w'] <= 12 and box['x'] + box['w'] <= 12 and 3 <= box['h'] <= 40):
                        raise ValueError('Panel dimensions out of bounds')
    if len(json.dumps(payload).encode()) > 65536:
        raise ValueError('Layout settings too large')
    return payload


class Preferences:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute('CREATE TABLE IF NOT EXISTS preferences (username TEXT PRIMARY KEY, revision INTEGER, payload TEXT)')

    def get(self, username):
        with closing(sqlite3.connect(self.path)) as database:
            row = database.execute('SELECT revision,payload FROM preferences WHERE username=?', (username,)).fetchone()
        return {'revision': row[0], 'settings': reconcile(json.loads(row[1]))} if row else {'revision': 0, 'settings': defaults()}

    def put(self, username, settings, revision):
        validate(settings)
        with closing(sqlite3.connect(self.path, timeout=5)) as database, database:
            database.execute('BEGIN IMMEDIATE')
            current = database.execute('SELECT revision FROM preferences WHERE username=?', (username,)).fetchone()
            expected = current[0] if current else 0
            if type(revision) is not int or revision != expected:
                raise ValueError('Settings changed on another device. Reload before saving.')
            database.execute('INSERT OR REPLACE INTO preferences VALUES (?,?,?)', (username, expected + 1, json.dumps(settings)))
        return {'revision': expected + 1, 'settings': settings}
