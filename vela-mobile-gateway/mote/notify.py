"""Notification decision + outbox. Interrupt vs digest vs drop; dedupe, cooldown, daily budget, quiet hours, snooze, delivery tracking."""
import datetime, json, urllib.request, uuid
from .db import now
from . import audit

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo('Europe/London')
except Exception:  # pragma: no cover
    TZ = datetime.timezone.utc

DEFAULTS = {'budget_per_day': 6, 'cooldown_s': 900, 'dedupe_window_s': 6 * 3600, 'quiet_start': 22, 'quiet_end': 7,
            'interrupt_min': 70, 'digest_min': 30, 'critical_min': 90, 'hide_content': True}
CAT_BASE = {'infra': 70, 'security': 85, 'deadline': 65, 'objective_done': 55, 'research': 40, 'briefing': 35, 'reminder': 75, 'info': 20}

def setting(db, k):
    r = db.one('SELECT v FROM settings WHERE k=?', (f'notify.{k}',))
    return json.loads(r['v']) if r else DEFAULTS[k]

def set_setting(db, k, v):
    if k not in DEFAULTS: raise KeyError(k)
    db.x('INSERT OR REPLACE INTO settings VALUES(?,?)', (f'notify.{k}', json.dumps(v)))

def score(category, urgency=0, user_waiting=False, overdue=False):
    s = CAT_BASE.get(category, 20) + min(max(urgency, 0), 30) + (10 if overdue else 0) + (15 if user_waiting else 0)
    return min(s, 100)

def in_quiet(db, t=None):
    h = datetime.datetime.fromtimestamp(t or now(), TZ).hour
    a, b = setting(db, 'quiet_start'), setting(db, 'quiet_end')
    return (h >= a or h < b) if a > b else (a <= h < b)

def submit(db, category, title, body, importance=None, dedupe_key=None, objective_id='', deep_link='', t=None, **kw):
    """Returns (id, decision) where decision in interrupt|digest|dropped|suppressed."""
    t = t or now()
    imp = importance if importance is not None else score(category, **kw)
    dk = dedupe_key or f'{category}:{title}'
    nid = uuid.uuid4().hex[:12]
    def rec(status, reason, digest=0):
        db.x('INSERT INTO notifications(id,category,title,body,importance,dedupe_key,status,reason,created,objective_id,digest,deep_link,group_key) '
             'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (nid, category, title, body, imp, dk, status, reason, t, objective_id, digest, deep_link, category))
    if db.one("SELECT 1 FROM notifications WHERE dedupe_key=? AND created>? AND status!='dropped'", (dk, t - setting(db, 'dedupe_window_s'))):
        rec('suppressed', 'duplicate'); return nid, 'suppressed'
    if imp < setting(db, 'digest_min'):
        rec('dropped', 'low importance'); return nid, 'dropped'
    crit = imp >= setting(db, 'critical_min')
    if imp < setting(db, 'interrupt_min'):
        rec('pending', 'digest', 1); return nid, 'digest'
    if not crit:
        if in_quiet(db, t): rec('pending', 'quiet hours -> digest', 1); return nid, 'digest'
        sent = db.one("SELECT COUNT(*) n FROM notifications WHERE status='sent' AND digest=0 AND sent_at>?", (t - 86400,))['n']
        if sent >= setting(db, 'budget_per_day'): rec('pending', 'budget exhausted -> digest', 1); return nid, 'digest'
        last = db.one("SELECT MAX(sent_at) m FROM notifications WHERE category=? AND status='sent' AND digest=0", (category,))['m']
        if last and t - last < setting(db, 'cooldown_s'): rec('pending', 'cooldown -> digest', 1); return nid, 'digest'
    rec('pending', 'interrupt'); return nid, 'interrupt'

def deliver_pending(db, sender, t=None, max_attempts=5):
    """sender(payload)->None, raises on failure. Opaque payload when hide_content (default)."""
    t = t or now(); out = []
    for r in db.all("SELECT * FROM notifications WHERE status='pending' AND digest=0 AND snooze_until<=? ORDER BY importance DESC", (t,)):
        payload = {'id': r['id'], 'category': r['category'], 'priority': 'high' if r['importance'] >= 90 else 'default', 'link': r['deep_link']}
        if setting(db, 'hide_content'): payload.update(title='Mote', body='You have an update')
        else: payload.update(title=r['title'], body=r['body'])
        try:
            sender(payload)
            db.x("UPDATE notifications SET status='sent',sent_at=?,attempts=attempts+1 WHERE id=?", (t, r['id'])); out.append(r['id'])
        except Exception as e:
            st = 'failed' if r['attempts'] + 1 >= max_attempts else 'pending'
            db.x('UPDATE notifications SET status=?,attempts=attempts+1,reason=? WHERE id=?', (st, f'delivery error: {e}'[:200], r['id']))
    return out

def snooze(db, nid, seconds, t=None):
    db.x("UPDATE notifications SET status='pending',snooze_until=? WHERE id=?", ((t or now()) + seconds, nid))

def dismiss(db, nid):
    db.x("UPDATE notifications SET status='dismissed' WHERE id=?", (nid,))

def build_digest(db, t=None):
    """Collect pending digest items into one briefing notification."""
    rows = db.all("SELECT * FROM notifications WHERE status='pending' AND digest=1 ORDER BY importance DESC")
    if not rows: return None
    body = '\n'.join(f"- [{r['category']}] {r['title']}" for r in rows)
    db.x("UPDATE notifications SET status='digested' WHERE status='pending' AND digest=1")
    return submit(db, 'briefing', f'Briefing: {len(rows)} items', body, importance=75, dedupe_key=f'digest:{int(t or now())}', t=t)

def ntfy_sender(base_url, topic, token=None):
    def send(p):
        req = urllib.request.Request(f'{base_url.rstrip("/")}/{topic}', data=p['body'].encode(), method='POST')
        req.add_header('Title', p['title']); req.add_header('Priority', '4' if p['priority'] == 'high' else '3')
        req.add_header('Tags', p['category'])
        if p.get('link'): req.add_header('Click', p['link'])
        if token: req.add_header('Authorization', f'Bearer {token}')
        urllib.request.urlopen(req, timeout=10).read()
    return send
