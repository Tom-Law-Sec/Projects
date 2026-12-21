"""Event-driven engine: objectives -> jobs -> handlers -> notifications. Deterministic first; Ada only for 'research'."""
import hashlib, ipaddress, json, re, socket, urllib.parse, urllib.request, uuid, datetime
from .db import now
from . import queue, autonomy, notify, audit
from .untrusted import wrap, parse_proposals
from .llm import Gate

STATES = ['idle', 'sleeping', 'waking', 'listening', 'thinking', 'researching', 'working', 'speaking', 'happy', 'celebrating',
          'concerned', 'notifying', 'waiting']
MAX_STEPS = 6

def set_activity(db, state, detail='', ttl=60):
    assert state in STATES
    db.x('INSERT INTO activity(state,detail,ts,expires) VALUES(?,?,?,?)', (state, detail, now(), now() + ttl))
    db.x('DELETE FROM activity WHERE id < (SELECT MAX(id) FROM activity) - 200')

def get_activity(db, t=None):
    """Truthful: expired 'working' decays to idle (or sleeping in quiet hours/paused)."""
    t = t or now()
    r = db.one('SELECT * FROM activity ORDER BY id DESC LIMIT 1')
    if autonomy.paused(db): return {'state': 'sleeping', 'detail': 'paused'}
    if r and r['expires'] > t: return {'state': r['state'], 'detail': r['detail']}
    return {'state': 'sleeping' if notify.in_quiet(db, t) else 'idle', 'detail': ''}

# ---- objectives ----
def create_objective(db, title, kind, spec=None, interval_s=0, next_run=None, actor='user'):
    oid = uuid.uuid4().hex[:10]
    db.x('INSERT INTO objectives(id,title,kind,spec,next_run,interval_s,created,updated) VALUES(?,?,?,?,?,?,?,?)',
         (oid, title, kind, json.dumps(spec or {}), next_run or now(), interval_s, now(), now()))
    audit.log(db, actor, 'objective.create', {'id': oid, 'title': title, 'kind': kind}); return oid

def parse_natural(text, t=None):
    """Rule-based NL -> objective. Unrecognised text becomes a 'research' objective that Ada may refine later."""
    t = now() if t is None else t; s = text.strip(); low = s.lower()
    m = re.match(r'remind me (?:to )?(.+?) in (\d+) ?(minute|min|hour|day|week)s?$', low)
    if m:
        mult = {'minute': 60, 'min': 60, 'hour': 3600, 'day': 86400, 'week': 604800}[m.group(3)]
        return dict(title=s, kind='reminder', spec={'text': m.group(1)}, next_run=t + int(m.group(2)) * mult)
    m = re.search(r'(?:monitor|watch|keep an eye on) (https?://\S+)', s, re.I)
    if m: return dict(title=s, kind='monitor.http', spec={'url': m.group(1)}, interval_s=900)
    if re.search(r'\b(briefing|daily summary|morning summary)\b', low): return dict(title=s, kind='briefing', interval_s=86400)
    return dict(title=s, kind='research', spec={'query': s}, interval_s=86400)

def set_status(db, oid, status, actor='user'):
    db.x('UPDATE objectives SET status=?,updated=? WHERE id=?', (status, now(), oid)); audit.log(db, actor, f'objective.{status}', {'id': oid})

def resolve_checked(db, host, port):
    """-> one validated IP string. Public addresses only, unless host is in settings 'monitor.internal_allow'."""
    allow = json.loads((db.one("SELECT v FROM settings WHERE k='monitor.internal_allow'") or {'v': '[]'})['v'])
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addrs = [ipaddress.ip_address(a[4][0]) for a in infos]
    if host not in allow and not all(a.is_global for a in addrs): raise ValueError('monitor target not allowed (private/unsafe address)')
    return str(addrs[0])

def url_allowed(db, url):
    u = urllib.parse.urlparse(url)
    if u.scheme not in ('http', 'https') or not u.hostname or u.username: return False
    try: resolve_checked(db, u.hostname, u.port or 443); return True
    except Exception: return False

# ---- handlers ----
class Engine:
    def __init__(self, db, reasoner=None, fetch=None):
        self.db, self.reasoner = db, reasoner
        self.fetch = fetch or self._fetch
        self.handlers = {'reminder': self.h_reminder, 'monitor.http': self.h_monitor, 'briefing': self.h_briefing, 'research': self.h_research}

    def _fetch(self, url):
        """Resolve once, validate, then connect to that exact IP (no DNS rebinding window); redirects are not followed."""
        import http.client, ssl
        u = urllib.parse.urlparse(url); port = u.port or (443 if u.scheme == 'https' else 80)
        ip = resolve_checked(self.db, u.hostname, port)
        class Pinned(http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection):
            def connect(c):
                c.sock = socket.create_connection((ip, port), c.timeout)
                if u.scheme == 'https': c.sock = ssl.create_default_context().wrap_socket(c.sock, server_hostname=u.hostname)
        conn = Pinned(u.hostname, port, timeout=15)
        try:
            conn.request('GET', (u.path or '/') + ('?' + u.query if u.query else ''), headers={'User-Agent': 'mote/1', 'Host': u.netloc})
            r = conn.getresponse(); return r.status, r.read(200_000)
        finally: conn.close()

    def schedule_due(self, t=None):
        t = t or now()
        if autonomy.paused(self.db): return 0
        n = 0
        for o in self.db.all("SELECT * FROM objectives WHERE status='active' AND next_run<=?", (t,)):
            key = f"obj:{o['id']}:{int(o['next_run'])}"            # idempotent per scheduled slot
            queue.enqueue(self.db, o['kind'], {'objective': o['id']}, o['id'], idem_key=key, run_at=t)
            nxt = (o['next_run'] + o['interval_s'] * max(1, int((t - o['next_run']) // o['interval_s']) + 1)) if o['interval_s'] else None
            self.db.x("UPDATE objectives SET next_run=?,status=? WHERE id=?", (nxt, 'active' if nxt else 'running_once', o['id'])); n += 1
        return n

    def run_one(self, t=None):
        if autonomy.paused(self.db): return None
        job = queue.lease(self.db, t=t)
        if not job: return None
        o = self.db.one('SELECT * FROM objectives WHERE id=?', (job['objective_id'],))
        if o is None or o['status'] in ('paused', 'done', 'failed'):
            queue.complete(self.db, job['id']); return 'skipped'
        try:
            set_activity(self.db, 'working', o['title'][:80])
            self.handlers[job['kind']](job, o, t)
            queue.complete(self.db, job['id'])
            self.db.x("UPDATE objectives SET fail_count=0,status=CASE WHEN status='running_once' THEN 'done' ELSE status END WHERE id=?", (o['id'],))
            return 'done'
        except Gate as g:   # not a failure: defer without burning attempts
            self.db.x("UPDATE jobs SET status='queued',attempts=attempts-1,run_at=?,error=? WHERE id=?", ((t or now()) + 1800, f'gated: {g}', job['id']))
            return 'gated'
        except Exception as e:
            r = queue.fail(self.db, job, e, t)
            self.db.x('UPDATE objectives SET fail_count=fail_count+1 WHERE id=?', (o['id'],))
            if self.db.one('SELECT fail_count>=max_fail f FROM objectives WHERE id=?', (o['id'],))['f']:
                set_status(self.db, o['id'], 'failed', 'mote')
                notify.submit(self.db, 'infra', f'Objective failed repeatedly: {o["title"][:60]}', str(e)[:200], objective_id=o['id'], t=t)
            return r

    def tick(self, t=None, sender=None):
        self.schedule_due(t)
        for _ in range(20):
            if not self.run_one(t): break
        if sender: notify.deliver_pending(self.db, sender, t)

    # reminder: deterministic
    def h_reminder(self, job, o, t):
        spec = json.loads(o['spec'])
        notify.submit(self.db, 'reminder', f"Reminder: {spec.get('text','')}", spec.get('text', ''), objective_id=o['id'],
                      dedupe_key=f"rem:{job['idem_key']}", t=t)

    # monitor: deterministic change detection, no LLM
    def h_monitor(self, job, o, t):
        if autonomy.check(self.db, 'monitor.http', scope=json.loads(o['spec'])['url']) != 'allow': raise Gate('monitor.http not permitted')
        spec = json.loads(o['spec'])
        if not url_allowed(self.db, spec['url']): raise ValueError('monitor target not allowed (private/unsafe address)')
        try: status, body = self.fetch(spec['url'])
        except Exception as e: status, body = 0, str(e).encode()
        h = hashlib.sha256(body).hexdigest()[:16] if status else 'error'
        prev = json.loads(o['last_result'] or '{}')
        if status != 200 and prev.get('status') != status:
            notify.submit(self.db, 'infra', f"{spec['url']} is down ({status})", '', urgency=10, objective_id=o['id'], dedupe_key=f"down:{spec['url']}", t=t)
        elif status == 200 and prev.get('status') not in (None, 200):
            notify.submit(self.db, 'infra', f"{spec['url']} recovered", '', objective_id=o['id'], dedupe_key=f"up:{spec['url']}:{int(t or now())//3600}", t=t)
        elif status == 200 and prev.get('hash') and prev['hash'] != h and spec.get('notify_changes'):
            notify.submit(self.db, 'research', f"Change detected: {spec['url']}", '', objective_id=o['id'], dedupe_key=f"chg:{spec['url']}:{h}", t=t)
        self.db.x('UPDATE objectives SET last_result=? WHERE id=?', (json.dumps({'status': status, 'hash': h}), o['id']))

    def h_briefing(self, job, o, t):
        r = notify.build_digest(self.db, t)
        self.db.x('UPDATE objectives SET last_result=? WHERE id=?', (json.dumps({'items': bool(r)}), o['id']))

    # research: bounded multi-step via Ada, checkpointed, untrusted-safe
    def h_research(self, job, o, t):
        if not self.reasoner: raise Gate('no reasoner configured')
        spec = json.loads(o['spec']); cp = json.loads(job['checkpoint'] or '{}')
        step = cp.get('step', 0)
        if step >= MAX_STEPS: raise RuntimeError('step budget exhausted')
        set_activity(self.db, 'researching', o['title'][:80], 300)
        prompt = f"Objective: {spec.get('query')}\nContext:\n{wrap('objective-notes', cp.get('notes',''))}"
        raw = self.reasoner.ask(prompt, t)
        prop = parse_proposals(raw)
        for a in prop['actions']:
            v = autonomy.check(self.db, a['cap'], a['detail'])   # consequential => approval record, not execution
            audit.log(self.db, 'mote', 'proposal', {'cap': a['cap'], 'verdict': v, 'detail': a['detail']})
        queue.checkpoint(self.db, job['id'], {'step': step + 1, 'notes': prop['summary']})
        if prop['summary']:
            notify.submit(self.db, 'research', f"Research update: {o['title'][:60]}", prop['summary'], objective_id=o['id'],
                          dedupe_key=f"res:{o['id']}:{hashlib.sha1(prop['summary'].encode()).hexdigest()[:8]}", t=t)
