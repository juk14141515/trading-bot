import base64, os, tempfile, unittest, json
from tests.test_live import T as Base, Fake, feed
from ponder_live.web import create_app
import re

class W(Base):
    def setUp(self):
        super().setUp()
        self.app = create_app(self.e, 'u', 'p').test_client()
        self.h = {'Authorization': 'Basic ' + base64.b64encode(b'u:p').decode()}
        page = self.app.get('/', headers=self.h).get_data(as_text=True)
        self.tok = re.search(r'const T="([^"]+)"', page).group(1)
    def post(self, path, conf='', tok=True):
        h = dict(self.h); 
        if tok: h['X-Token'] = self.tok
        return self.app.post(path, headers=h, json={'confirm': conf})
    def test_requires_login(self): self.assertEqual(self.app.get('/api/status').status_code, 401)
    def test_post_needs_token(self): self.assertEqual(self.post('/api/start', 'START', tok=False).status_code, 403)
    def test_start_needs_typed_confirm(self):
        self.assertEqual(self.post('/api/start', '').status_code, 400); self.assertEqual(self.c.state, 'PAUSED')
    def test_start_and_pause(self):
        self.assertEqual(self.post('/api/start', 'START').status_code, 200); self.assertEqual(self.c.state, 'RUNNING')
        self.assertEqual(self.post('/api/pause').status_code, 200); self.assertEqual(self.c.state, 'PAUSED')
    def test_close_all_confirm(self):
        self.assertEqual(self.post('/api/close-all', 'yes').status_code, 400); self.assertFalse(self.f.closed)
        self.assertEqual(self.post('/api/close-all', 'CLOSE').status_code, 200); self.assertTrue(self.f.closed)
    def test_status(self):
        j = self.app.get('/api/status', headers=self.h).get_json(); self.assertEqual(j['state'], 'PAUSED'); self.assertTrue(j['checks'])
    def test_replay_exposes_session_method_and_withholds_legacy_report(self):
        directory=os.path.join(self.d,'research');os.makedirs(directory)
        report=dict(generated_at='2026-12-21T18:00:00Z',data_through='2026-12-18',windows={},
                    method=dict(schema=2,session_aware=True,exact_live_replay=False))
        path=os.path.join(directory,'replay_latest.json')
        with open(path,'w') as handle:json.dump(report,handle)
        value=self.app.get('/api/status',headers=self.h).get_json()['replay']
        self.assertTrue(value['method']['session_aware']);self.assertFalse(value['method']['exact_live_replay'])
        report.pop('method')
        with open(path,'w') as handle:json.dump(report,handle)
        self.assertIsNone(self.app.get('/api/status',headers=self.h).get_json()['replay'])
del Base
if __name__ == '__main__': unittest.main()
