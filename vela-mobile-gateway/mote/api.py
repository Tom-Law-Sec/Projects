"""mote-core HTTP API (loopback only). Auth: bearer service token held by mobile-gateway / web UI proxy.
User-authority actions (autonomy, grants, approvals) additionally require header X-Reauth: 1, set by the gateway only after fresh biometric/session re-auth."""
import hmac, json, os, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .db import DB, now
from . import engine, autonomy, notify, audit

def make_handler(db, token):
    class H(BaseHTTPRequestHandler):
        server_version = 'mote'
        def log_message(self, *a): pass
        def _send(self, code, obj):
            b = json.dumps(obj, default=str).encode()
            self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
        def _auth(self):
            a = self.headers.get('Authorization', '')
            return a.startswith('Bearer ') and hmac.compare_digest(a[7:], token)
        def _body(self):
            n = int(self.headers.get('Content-Length') or 0)
            return json.loads(self.rfile.read(min(n, 65536)) or b'{}') if n else {}
        def _reauth(self): return self.headers.get('X-Reauth') == '1'
        def handle_any(self, m):
            if not self._auth(): return self._send(401, {'error': 'unauthorized'})
            p = self.path.split('?')[0]
            try:
                return self.route(m, p)
            except PermissionError as e: return self._send(403, {'error': str(e)})
            except (ValueError, KeyError) as e: return self._send(400, {'error': str(e)})
        def route(self, m, p):
            if m == 'GET' and p == '/status':
                return self._send(200, {'activity': engine.get_activity(db), 'level': autonomy.get_level(db), 'paused': autonomy.paused(db),
                    'audit_ok': audit.verify(db), 'queued': db.one("SELECT COUNT(*) n FROM jobs WHERE status IN ('queued','leased')")['n'],
                    'dead': db.one("SELECT COUNT(*) n FROM jobs WHERE status='dead'")['n'],
                    'tokens_today': (db.one("SELECT value FROM usage WHERE metric='tokens' ORDER BY day DESC") or {'value': 0})['value']})
            if m == 'GET' and p == '/objectives': return self._send(200, [dict(r) for r in db.all('SELECT * FROM objectives ORDER BY created DESC')])
            if m == 'POST' and p == '/objectives':
                text = str(self._body().get('text', ''))[:500]
                if not text.strip(): raise ValueError('text required')
                return self._send(201, {'id': engine.create_objective(db, **engine.parse_natural(text))})
            mm = re.fullmatch(r'/objectives/(\w+)/(pause|resume|done)', p)
            if m == 'POST' and mm:
                engine.set_status(db, mm[1], {'pause': 'paused', 'resume': 'active', 'done': 'done'}[mm[2]]); return self._send(200, {'ok': True})
            if m == 'POST' and p == '/pause': autonomy.set_paused(db, True, 'user'); return self._send(200, {'ok': True})
            if m == 'POST' and p == '/resume': autonomy.set_paused(db, False, 'user'); return self._send(200, {'ok': True})
            if m == 'POST' and p == '/emergency-stop': autonomy.set_paused(db, True, 'user', emergency=True); return self._send(200, {'ok': True})
            if m == 'GET' and p == '/notifications':
                return self._send(200, [dict(r) for r in db.all('SELECT * FROM notifications ORDER BY created DESC LIMIT 100')])
            mm = re.fullmatch(r'/notifications/(\w+)/(snooze|dismiss)', p)
            if m == 'POST' and mm:
                if mm[2] == 'snooze': notify.snooze(db, mm[1], int(self._body().get('seconds', 3600)))
                else: notify.dismiss(db, mm[1])
                return self._send(200, {'ok': True})
            if m == 'GET' and p == '/audit': return self._send(200, [dict(r) for r in db.all('SELECT * FROM audit ORDER BY id DESC LIMIT 100')])
            if m == 'GET' and p == '/approvals': return self._send(200, [dict(r) for r in db.all("SELECT * FROM approvals WHERE status='pending'")])
            # --- user-authority (re-auth required) ---
            if m in ('POST', 'PUT') and p in ('/autonomy', '/grants', '/approvals/decide', '/settings/notify'):
                if not self._reauth(): raise PermissionError('re-authentication required')
                b = self._body()
                if p == '/autonomy': autonomy.set_level(db, int(b['level']), 'user')
                elif p == '/grants': autonomy.grant(db, b['capability'], b.get('scope', ''), 'user')
                elif p == '/approvals/decide': autonomy.decide(db, b['id'], bool(b['approve']), 'user')
                else:
                    for k, v in b.items():
                        if k == 'monitor.internal_allow': db.x("INSERT OR REPLACE INTO settings VALUES('monitor.internal_allow',?)", (json.dumps([str(x) for x in v][:50]),)); audit.log(db, 'user', 'monitor.allow', {'hosts': v})
                        else: notify.set_setting(db, k, v)
                return self._send(200, {'ok': True})
            return self._send(404, {'error': 'not found'})
        def do_GET(self): self.handle_any('GET')
        def do_POST(self): self.handle_any('POST')
        def do_PUT(self): self.handle_any('PUT')
    return H

def serve(db_path, token, port=8830, sender=None, reasoner=None):
    import threading, time
    db = DB(db_path); eng = engine.Engine(db, reasoner)
    def loop():
        while True:
            try: eng.tick(sender=sender)
            except Exception: pass
            time.sleep(15)
    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(('127.0.0.1', port), make_handler(db, token)).serve_forever()

if __name__ == '__main__':
    from .notify import ntfy_sender
    tok = open(os.environ['MOTE_TOKEN_FILE']).read().strip()
    snd = ntfy_sender(os.environ['NTFY_URL'], os.environ['NTFY_TOPIC'], os.environ.get('NTFY_TOKEN')) if os.environ.get('NTFY_URL') else (lambda p: None)   # pull delivery: app fetches 'sent'
    from .llm import from_env
    serve(os.environ.get('MOTE_DB', '/var/lib/mote/mote.db'), tok, int(os.environ.get('MOTE_PORT', 8830)), snd,
          from_env(DB(os.environ.get('MOTE_DB', '/var/lib/mote/mote.db')), os.environ))
