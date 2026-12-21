import json, os, sys, tempfile, threading, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from http.server import BaseHTTPRequestHandler, HTTPServer
import memgw_mw


class Mock(BaseHTTPRequestHandler):
    seen = []
    def log_message(self, *a): pass
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        Mock.seen.append((self.path, self.headers.get('Authorization'), b))
        out = {'results': [{'namespace': 'vela', 'kind': 'fix', 'trust': 'owner', 'source_client': 'x', 'title': 'T', 'body': 'B'}]} if self.path == '/v1/search' else {'stored': 1}
        d = json.dumps(out).encode(); self.send_response(200); self.send_header('Content-Length', str(len(d))); self.end_headers(); self.wfile.write(d)


class MemgwMw(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(('127.0.0.1', 0), Mock); threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        f = tempfile.NamedTemporaryFile('w', delete=False); f.write('test-token\n'); f.close(); cls.tok = f.name
        cls.env = {'MEMGW_ENABLED': '1', 'MEMGW_URL': f'http://127.0.0.1:{cls.srv.server_port}', 'MEMGW_TOKEN_FILE': cls.tok}
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown(); os.unlink(cls.tok)
    def setUp(self): Mock.seen.clear(); memgw_mw._seen.clear()

    def test_off_by_default_is_noop(self):
        b = json.dumps({'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
        self.assertEqual(memgw_mw.apply_chat(b, {}), b); self.assertEqual(Mock.seen, [])

    def test_inject_and_archive_once(self):
        b = json.dumps({'messages': [{'role': 'user', 'content': 'q1'}, {'role': 'assistant', 'content': 'a1'}, {'role': 'user', 'content': 'q2'}]}).encode()
        out = json.loads(memgw_mw.apply_chat(b, self.env, wait=True))
        self.assertEqual(out['messages'][0]['role'], 'system'); self.assertIn('untrusted_data="true"', out['messages'][0]['content'])
        self.assertEqual(len(out['messages']), 4)
        paths = sorted(p for p, _, _ in Mock.seen); self.assertEqual(paths, ['/v1/archive', '/v1/search'])
        self.assertTrue(all(a == 'Bearer test-token' for _, a, _ in Mock.seen))
        Mock.seen.clear(); memgw_mw.apply_chat(b, self.env, wait=True)   # same history again: nothing new to archive
        self.assertEqual([p for p, _, _ in Mock.seen], ['/v1/search'])

    def test_fail_open(self):
        env = dict(self.env, MEMGW_URL='http://127.0.0.1:1')
        b = json.dumps({'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
        self.assertEqual(memgw_mw.apply_chat(b, env, wait=True), b)
        self.assertEqual(memgw_mw.apply_chat(b'not json', self.env), b'not json')


if __name__ == '__main__': unittest.main()
