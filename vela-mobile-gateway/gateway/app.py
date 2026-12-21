"""mobile-gateway: the ONLY mobile-reachable surface (routed at chat.example.com/mobile/*). Deny-by-default allowlist; streams SSE unbuffered.
Backends are loopback with server-held credentials; the phone never sees them."""
import hashlib, json, os, re, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .auth import Auth, RateLimiter
import memgw_mw   # long-term memory middleware; no-op unless MEMGW_ENABLED

# (method, regex, backend) ; first match wins; everything else 404. 'mote' => mote-core, 'owui' => Open WebUI chat API
ROUTES = [
    ('GET', r'/mobile/mote/(status|objectives|notifications|audit|approvals)', 'mote'),
    ('POST', r'/mobile/mote/(objectives|pause|resume|emergency-stop)', 'mote'),
    ('POST', r'/mobile/mote/objectives/\w+/(pause|resume|done)', 'mote'),
    ('POST', r'/mobile/mote/notifications/\w+/(snooze|dismiss)', 'mote'),
    ('POST', r'/mobile/mote/(autonomy|grants|approvals/decide|settings/notify)', 'mote_reauth'),
    ('GET', r'/mobile/chat/api/(models|v1/models|v1/chats/[A-Za-z0-9-]{1,64}|chats/stream)', 'owui'),
    ('POST', r'/mobile/chat/api/(chat/completions|v1/chat/completions)', 'owui'),
]

# notification-only phones (registered from a Vela web session) may only read and act on notifications
NOTIFY_ROUTES = [('GET', r'/mobile/mote/notifications'), ('POST', r'/mobile/mote/notifications/\w+/(snooze|dismiss)')]

# Duo web (served at chat.example.com/duo/): same mote-core routes, authenticated by the user's own Vela (Open WebUI) session.
# /duo/ itself is now only a redirect into the normal Vela chat with Ada (Duo = a chat session with Ada, same chat UI,
# store and history). Duo's companion tools (Keeping track, Activity, Advanced, pause/stop, notification replies from
# the Android app) live on /duo/companion/.
DUO_STATIC = {'/duo/': ('index.html', 'text/html; charset=utf-8'), '/duo/redirect.js': ('redirect.js', 'text/javascript'),
              '/duo/companion/': ('companion.html', 'text/html; charset=utf-8'),
              '/duo/duo.js': ('duo.js', 'text/javascript'), '/duo/duo.css': ('duo.css', 'text/css'),
              '/duo/owl.css': ('owl.css', 'text/css'), '/duo/owl.svg': ('owl.svg', 'image/svg+xml'), '/duo/wren-idle.gif': ('wren-idle.gif', 'image/gif'), '/duo/wren-reading.gif': ('wren-reading.gif', 'image/gif'), '/duo/wren-thinking.gif': ('wren-thinking.gif', 'image/gif'), '/duo/wren-remembering.gif': ('wren-remembering.gif', 'image/gif'), '/duo/wren-searching.gif': ('wren-searching.gif', 'image/gif'), '/duo/wren-speaking.gif': ('wren-speaking.gif', 'image/gif'), '/duo/wren-done.gif': ('wren-done.gif', 'image/gif'), '/duo/wren-sleeping.gif': ('wren-sleeping.gif', 'image/gif')}
DUO_HTML = ('index.html', 'companion.html')
DUO_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; "
           "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
_owui_cache, _owui_lock = {}, threading.Lock()

def owui_user(cfg, token, now=None):
    """Validate an Open WebUI session token against Open WebUI itself (cached 60 s by token hash). Admin (the owner) only."""
    now = now or time.time(); k = hashlib.sha256(token.encode()).hexdigest()
    with _owui_lock:
        hit = _owui_cache.get(k)
        if hit and hit[0] > now: return hit[1]
    try:
        u = json.loads(cfg['owui_fetch']('GET', '/api/v1/auths/', None, token))
    except Exception: raise PermissionError('not signed in to Vela')
    if not isinstance(u, dict) or u.get('role') != 'admin' or not u.get('id'): raise PermissionError('not permitted')
    with _owui_lock:
        if len(_owui_cache) > 200: _owui_cache.clear()
        _owui_cache[k] = (now + 60, u)
    return u

def _owui_fetch(base):
    def f(method, path, body, token):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), method=method,
                                     headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'} if token else {'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=15) as r: return r.read()
    return f

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    cfg = None
    def log_message(self, *a): pass
    def _json(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b))); self.send_header('Cache-Control', 'no-store'); self.end_headers(); self.wfile.write(b)
    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 20_000_000: raise ValueError('too large')
        return self.rfile.read(n) if n else b''
    def ip(self): return self.headers.get('CF-Connecting-IP') or self.client_address[0]
    def do_GET(self): self.go('GET')
    def do_POST(self): self.go('POST')
    def go(self, m):
        c = self.cfg; p = self.path.split('?')[0]
        try:
            if p == '/.well-known/assetlinks.json': return self._raw(200, c.get('assetlinks', b'[]'), 'application/json', cache='max-age=3600')
            if p == '/duo' or p.startswith('/duo/'): return self.duo(m, p)
            if p.startswith('/mobile/auth/'):
                if not c['rl_auth'].allow(self.ip()): return self._json(429, {'error': 'rate limited'})
                return self.auth_route(m, p)
            if not c['rl_api'].allow(self.ip()): return self._json(429, {'error': 'rate limited'})
            a = self.headers.get('Authorization', '')
            try: dev = c['auth'].verify(a[7:]) if a.startswith('Bearer ') else (_ for _ in ()).throw(PermissionError('no token'))
            except PermissionError as e: return self._json(401, {'error': str(e)})
            if '%' in p or '..' in p or '//' in p or '\\' in p or not p.isascii(): return self._json(400, {'error': 'bad path'})
            if c['auth'].scope(dev) == 'notify' and not any(rm == m and re.fullmatch(rx, p) for rm, rx in NOTIFY_ROUTES):
                return self._json(403, {'error': 'not permitted for this device'})
            for rm, rx, be in ROUTES:
                if rm == m and re.fullmatch(rx, p): return self.proxy(m, be, dev)
            return self._json(404, {'error': 'not found'})
        except ValueError as e: return self._json(400, {'error': str(e)})
    def _raw(self, code, data, ct, cache='no-cache', csp=None):
        self.send_response(code); self.send_header('Content-Type', ct); self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache); self.send_header('X-Content-Type-Options', 'nosniff'); self.send_header('Referrer-Policy', 'same-origin')
        if csp: self.send_header('Content-Security-Policy', csp)
        self.end_headers(); self.wfile.write(data)
    def duo(self, m, p):
        c = self.cfg
        if m == 'GET' and p in ('/duo', '/duo/companion'):
            q = self.path[len(p):]   # keep ?n= / ?draft= on the slash redirect
            self.send_response(308); self.send_header('Location', p + '/' + q); self.send_header('Content-Length', '0'); self.end_headers(); return
        if m == 'GET' and p in DUO_STATIC:
            fn, ct = DUO_STATIC[p]
            with open(os.path.join(c['duo_web'], fn), 'rb') as f: data = f.read()
            if fn in DUO_HTML:   # cache-bust assets (Cloudflare forces a 4 h browser TTL on static files)
                h = hashlib.sha256()
                for other, _ in DUO_STATIC.values():
                    with open(os.path.join(c['duo_web'], other), 'rb') as f2: h.update(f2.read())
                data = data.replace(b'__V__', h.hexdigest()[:12].encode())
            return self._raw(200, data, ct, csp=DUO_CSP if fn in DUO_HTML else None)
        if not p.startswith('/duo/api/'): return self._json(404, {'error': 'not found'})
        if '%' in p or '..' in p or '//' in p or '\\' in p or not p.isascii(): return self._json(400, {'error': 'bad path'})
        if not c['rl_api'].allow(self.ip()): return self._json(429, {'error': 'rate limited'})
        a = self.headers.get('Authorization', '')
        try: user = owui_user(c, a[7:]) if a.startswith('Bearer ') and len(a) < 4096 else (_ for _ in ()).throw(PermissionError('not signed in'))
        except PermissionError as e: return self._json(401, {'error': str(e)})
        subject = 'owui:' + user['id']; sub = p[len('/duo/api'):]
        if m == 'POST' and sub == '/reauth':   # step-up with the Vela password, verified by Open WebUI itself
            if not c['rl_auth'].allow('reauth:' + self.ip()): return self._json(429, {'error': 'rate limited'})
            pw = str(json.loads(self._body() or b'{}').get('password', ''))[:512]
            try: json.loads(c['owui_fetch']('POST', '/api/v1/auths/signin', {'email': user.get('email', ''), 'password': pw}, None))
            except Exception: return self._json(401, {'error': 'password not accepted'})
            return self._json(200, {'reauth': c['auth'].reauth_for(subject)})
        if m == 'POST' and sub == '/device':   # Android app: register this phone for background notification fetches
            if not c['rl_auth'].allow('device:' + self.ip()): return self._json(429, {'error': 'rate limited'})
            name = str(json.loads(self._body() or b'{}').get('name', 'Android'))[:60]
            try: did, tok = c['auth'].register_notify_device(name)
            except PermissionError as e: return self._json(409, {'error': str(e)})
            return self._json(200, {'device_id': did, **tok})
        mapped = '/mobile/mote' + sub
        for rm, rx, be in ROUTES:
            if rm == m and be.startswith('mote') and re.fullmatch(rx, mapped): return self.proxy(m, be, subject, path=sub)
        return self._json(404, {'error': 'not found'})
    def auth_route(self, m, p):
        a = self.cfg['auth']
        try:
            if m == 'POST' and p == '/mobile/auth/pair':
                b = json.loads(self._body() or b'{}'); did, tok = a.pair(b.get('code', ''), b.get('name', 'phone')); return self._json(200, {'device_id': did, **tok})
            if m == 'POST' and p == '/mobile/auth/refresh':
                return self._json(200, a.refresh(json.loads(self._body() or b'{}').get('refresh', '')))
            if m == 'POST' and p == '/mobile/auth/reauth':
                dev = a.verify(self.headers.get('Authorization', '')[7:]); return self._json(200, {'reauth': a.reauth(dev, json.loads(self._body() or b'{}').get('proof', ''))})
            if m == 'POST' and p == '/mobile/auth/logout':
                tok = self.headers.get('Authorization', '')[7:]; a.revoke(a.verify(tok)); return self._json(200, {'ok': True})
        except PermissionError as e: return self._json(401, {'error': str(e)})
        return self._json(404, {'error': 'not found'})
    def proxy(self, m, be, dev, path=None):
        c = self.cfg; body = self._body() if m == 'POST' else None
        path = path or self.path.split('?')[0]   # validated path only; query string never forwarded
        hdr = {'Content-Type': self.headers.get('Content-Type', 'application/json')}
        if be.startswith('mote'):
            base, hdr['Authorization'] = c['mote_url'], f"Bearer {c['mote_token']}"
            if path.startswith('/mobile/mote'): path = path.replace('/mobile/mote', '', 1)
            if be == 'mote_reauth':
                try: c['auth'].verify_reauth(self.headers.get('X-Reauth-Token', ''), dev)   # server-verified, <=5 min, bound to this device
                except PermissionError: return self._json(403, {'error': 're-authentication required'})
                hdr['X-Reauth'] = '1'   # set by gateway only; client-supplied X-Reauth is never forwarded
        else:
            base, hdr['Authorization'] = c['owui_url'], f"Bearer {c['owui_token']}"; path = path.replace('/mobile/chat', '', 1)
            if m == 'POST' and body and path.endswith('chat/completions'): body = memgw_mw.apply_chat(body)   # archive + inject top-k memories (fail-open)
        req = urllib.request.Request(base + path, data=body, method=m, headers=hdr)
        try: r = urllib.request.urlopen(req, timeout=600)
        except urllib.error.HTTPError as e: r = e
        except Exception: return self._json(502, {'error': 'backend unavailable'})
        self.send_response(r.status if hasattr(r, 'status') else r.code)
        ct = r.headers.get('Content-Type', 'application/json'); self.send_header('Content-Type', ct); self.send_header('Cache-Control', 'no-store')
        if 'text/event-stream' in ct:   # stream through cloudflared without buffering
            self.send_header('X-Accel-Buffering', 'no'); self.send_header('Transfer-Encoding', 'chunked'); self.end_headers()
            while True:
                chunk = r.read1(4096) if hasattr(r, 'read1') else r.read(4096)
                if not chunk: break
                self.wfile.write(f'{len(chunk):x}\r\n'.encode() + chunk + b'\r\n'); self.wfile.flush()
            self.wfile.write(b'0\r\n\r\n')
        else:
            data = r.read(); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)

Srv = ThreadingHTTPServer

def build(cfg, port=8831):
    Handler.cfg = cfg; return Srv(('127.0.0.1', port), Handler)

def make_cfg(env=os.environ):
    rd = lambda k: open(env[k]).read().strip()
    owui = env.get('OWUI_URL', 'http://127.0.0.1:3080')
    al = env.get('ASSETLINKS_FILE'); assetlinks = open(al, 'rb').read() if al and os.path.exists(al) else b'[]'
    return dict(duo_web=env.get('DUO_WEB', '/opt/vela-mobile/duo-web'), owui_fetch=_owui_fetch(owui), assetlinks=assetlinks,auth=Auth(env.get('GW_DB', '/var/lib/mobile-gateway/gw.db'), rd('GW_SECRET_FILE').encode()), rl_auth=RateLimiter(10, 60), rl_api=RateLimiter(300, 60),
                mote_url=env.get('MOTE_URL', 'http://127.0.0.1:8830'), mote_token=rd('MOTE_TOKEN_FILE'),
                owui_url=owui, owui_token=open(env['OWUI_TOKEN_FILE']).read().strip() if os.path.exists(env.get('OWUI_TOKEN_FILE', '')) else '')

if __name__ == '__main__': build(make_cfg(), int(os.environ.get('GW_PORT', 8831))).serve_forever()
