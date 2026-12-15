import base64, os, tempfile, unittest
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
del Base
if __name__ == '__main__': unittest.main()
