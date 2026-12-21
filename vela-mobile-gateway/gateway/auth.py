"""Device pairing, short-lived HS256 access tokens, rotating refresh tokens with reuse detection, revocation, rate limiting. Stdlib only."""
import base64, hashlib, hmac, json, secrets, sqlite3, threading, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY, name TEXT, created REAL, last_seen REAL, revoked INTEGER DEFAULT 0, pubkey TEXT DEFAULT '', reauth_secret TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS refresh(hash TEXT PRIMARY KEY, device_id TEXT, family TEXT, expires REAL, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS pairing(hash TEXT PRIMARY KEY, expires REAL, used INTEGER DEFAULT 0);
"""
ACCESS_TTL, REFRESH_TTL, PAIR_TTL, REAUTH_TTL = 900, 60 * 86400, 300, 300

def _b(x): return base64.urlsafe_b64encode(x).rstrip(b'=').decode()
def _ub(s): return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))
def _h(s): return hashlib.sha256(s.encode()).hexdigest()

class RateLimiter:
    def __init__(self, limit, window): self.limit, self.window, self.hits, self.l = limit, window, {}, threading.Lock()
    def allow(self, key, t=None):
        t = t or time.time()
        with self.l:
            q = [x for x in self.hits.get(key, []) if x > t - self.window]
            if len(q) >= self.limit: self.hits[key] = q; return False
            q.append(t); self.hits[key] = q; return True

class Auth:
    def __init__(self, path, secret: bytes):
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None); self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA); self.secret = secret; self.l = threading.RLock()
        if 'scope' not in [r[1] for r in self.c.execute('PRAGMA table_info(devices)')]:   # migration: device scopes
            self.c.execute("ALTER TABLE devices ADD COLUMN scope TEXT DEFAULT 'full'")

    # --- admin-side (CLI on server or authenticated web session) ---
    # One sqlite connection is shared by every ThreadingHTTPServer thread: every use of self.c must hold self.l,
    # otherwise concurrent requests fail with sqlite3.InterfaceError ("bad parameter or other API misuse").
    def new_pairing_code(self, t=None):
        code = secrets.token_urlsafe(9)
        with self.l: self.c.execute('INSERT INTO pairing VALUES(?,?,0)', (_h(code), (t or time.time()) + PAIR_TTL))
        return code

    # --- device-side ---
    MAX_NOTIFY_DEVICES = 5
    def register_notify_device(self, name, t=None):
        """Notification-only device (registered from a signed-in Vela session): no reauth secret, restricted routes, capped count."""
        t = t or time.time()
        with self.l:
            n = self.c.execute("SELECT COUNT(*) FROM devices WHERE scope='notify' AND revoked=0").fetchone()[0]
            if n >= self.MAX_NOTIFY_DEVICES: raise PermissionError('too many registered devices; revoke one first')
            did = secrets.token_hex(8)
            self.c.execute("INSERT INTO devices(id,name,created,last_seen,scope) VALUES(?,?,?,?, 'notify')", (did, name[:60], t, t))
            return did, self._issue(did, secrets.token_hex(8), t)

    def scope(self, did):
        with self.l: r = self.c.execute('SELECT scope FROM devices WHERE id=?', (did,)).fetchone()
        return (r and r['scope']) or 'full'

    def pair(self, code, name, t=None):
        t = t or time.time()
        with self.l:
            r = self.c.execute('SELECT * FROM pairing WHERE hash=?', (_h(code),)).fetchone()
            if not r or r['used'] or r['expires'] < t: raise PermissionError('invalid pairing code')
            self.c.execute('UPDATE pairing SET used=1 WHERE hash=?', (r['hash'],))
            did = secrets.token_hex(8)
            rs = secrets.token_urlsafe(32)
            self.c.execute('INSERT INTO devices(id,name,created,last_seen,reauth_secret) VALUES(?,?,?,?,?)', (did, name[:60], t, t, rs))
            tok = self._issue(did, secrets.token_hex(8), t); tok['reauth_secret'] = rs   # shown once; app keeps it in Keystore-backed storage, reads it only after BiometricPrompt
            return did, tok

    def _issue(self, did, family, t):
        rt = secrets.token_urlsafe(32)
        self.c.execute('INSERT INTO refresh VALUES(?,?,?,?,0)', (_h(rt), did, family, t + REFRESH_TTL))
        return {'access': self._jwt(did, t), 'refresh': rt, 'expires_in': ACCESS_TTL}

    def refresh(self, rt, t=None):
        t = t or time.time()
        with self.l:
            r = self.c.execute('SELECT * FROM refresh WHERE hash=?', (_h(rt),)).fetchone()
            if not r: raise PermissionError('invalid refresh')
            if r['used']:   # reuse => token theft: kill family and device
                self.c.execute('DELETE FROM refresh WHERE family=?', (r['family'],)); self.revoke(r['device_id']); raise PermissionError('refresh reuse detected; device revoked')
            dev = self.c.execute('SELECT revoked FROM devices WHERE id=?', (r['device_id'],)).fetchone()
            if r['expires'] < t or not dev or dev['revoked']: raise PermissionError('expired or revoked')
            self.c.execute('UPDATE refresh SET used=1 WHERE hash=?', (r['hash'],))
            self.c.execute('UPDATE devices SET last_seen=? WHERE id=?', (t, r['device_id']))
            return self._issue(r['device_id'], r['family'], t)

    # --- step-up (re-auth) ---
    @staticmethod
    def _proof(secret, did, step): return hmac.new(secret.encode(), f'reauth|{did}|{step}'.encode(), hashlib.sha256).hexdigest()
    def make_proof(self, did, t=None):   # used by tests/clients that know the secret
        with self.l: r = self.c.execute('SELECT reauth_secret FROM devices WHERE id=?', (did,)).fetchone()
        return self._proof(r['reauth_secret'], did, int((t or time.time()) // 30))
    def reauth(self, did, proof, t=None):
        t = t or time.time()
        with self.l: r = self.c.execute('SELECT reauth_secret,revoked FROM devices WHERE id=?', (did,)).fetchone()
        if not r or r['revoked'] or not r['reauth_secret']: raise PermissionError('no reauth')
        step = int(t // 30)
        if not any(hmac.compare_digest(self._proof(r['reauth_secret'], did, st), proof or '') for st in (step, step - 1)): raise PermissionError('bad proof')
        return self._sign({'sub': did, 'iat': int(t), 'exp': int(t) + REAUTH_TTL, 'typ': 'reauth'})
    def reauth_for(self, subject, t=None):   # subject already authenticated by a stronger path (e.g. password re-entry)
        t = t or time.time(); return self._sign({'sub': subject, 'iat': int(t), 'exp': int(t) + REAUTH_TTL, 'typ': 'reauth'})
    def verify_reauth(self, token, did, t=None):
        t = t or time.time()
        try:
            h, p, s = token.split('.')
            if not hmac.compare_digest(_b(hmac.new(self.secret, f'{h}.{p}'.encode(), hashlib.sha256).digest()), s): raise ValueError
            d = json.loads(_ub(p))
        except Exception: raise PermissionError('bad reauth token')
        if d.get('typ') != 'reauth' or d['sub'] != did or d['exp'] < t: raise PermissionError('reauth expired')

    def revoke(self, did):
        with self.l: self.c.execute('UPDATE devices SET revoked=1 WHERE id=?', (did,)); self.c.execute('DELETE FROM refresh WHERE device_id=?', (did,))

    def devices(self):
        with self.l: return [dict(r) for r in self.c.execute('SELECT id,name,created,last_seen,revoked FROM devices')]

    # --- tokens ---
    def _jwt(self, did, t): return self._sign({'sub': did, 'iat': int(t), 'exp': int(t) + ACCESS_TTL})
    def _sign(self, claims):
        h = _b(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode()); p = _b(json.dumps(claims).encode())
        return f'{h}.{p}.{_b(hmac.new(self.secret, f"{h}.{p}".encode(), hashlib.sha256).digest())}'

    def verify(self, token, t=None):
        """-> device id. Checks signature, exp, and that the device is not revoked (server-side revocation is immediate)."""
        t = t or time.time()
        try:
            h, p, s = token.split('.')
            if not hmac.compare_digest(_b(hmac.new(self.secret, f'{h}.{p}'.encode(), hashlib.sha256).digest()), s): raise ValueError
            if json.loads(_ub(h)).get('alg') != 'HS256': raise ValueError
            d = json.loads(_ub(p))
        except Exception: raise PermissionError('bad token')
        if d['exp'] < t or d.get('typ') == 'reauth': raise PermissionError('expired')
        with self.l: dev = self.c.execute('SELECT revoked FROM devices WHERE id=?', (d['sub'],)).fetchone()
        if not dev or dev['revoked']: raise PermissionError('revoked')
        return d['sub']
