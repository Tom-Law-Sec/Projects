"""Graduated autonomy L1-L4, capability table, approvals, kill switch.
The engine has NO code path to raise its own level or add grants: only api.py user-authenticated handlers call set_level/grant."""
import json, uuid
from .db import now
from . import audit

LEVELS = {1: 'reactive', 2: 'proactive', 3: 'delegated', 4: 'extended'}
# capability -> (min_level, consequential)
CAPS = {
    'read.memory': (1, False), 'read.sources': (2, False), 'notify': (2, False), 'monitor.http': (2, False),
    'research.web': (2, False), 'llm.background': (2, False),
    'write.memory.proposed': (2, False), 'task.recurring': (3, False), 'project-a.read': (2, False), 'forge.read': (2, False),
    'multi_stage': (4, False),
    # consequential: always need approval unless a narrow grant exists
    'send.external': (3, True), 'delete.data': (3, True), 'financial': (4, True), 'security.config': (4, True),
    'forge.dispatch': (3, True), 'calendar.write': (3, True),
}
NEVER_GRANTABLE = {'financial', 'security.config'}   # always per-action approval

def get_level(db):
    r = db.one("SELECT v FROM settings WHERE k='autonomy'"); return int(r['v']) if r else 2

def paused(db):
    r = db.one("SELECT v FROM settings WHERE k='paused'"); return bool(r and r['v'] == '1')

def set_level(db, level, actor):
    if actor != 'user': raise PermissionError('only the user may change autonomy')
    if level not in LEVELS: raise ValueError('bad level')
    db.x("INSERT OR REPLACE INTO settings VALUES('autonomy',?)", (str(level),)); audit.log(db, actor, 'autonomy.set', {'level': level})

def set_paused(db, on, actor, emergency=False):
    db.x("INSERT OR REPLACE INTO settings VALUES('paused',?)", ('1' if on else '0',))
    audit.log(db, actor, 'emergency_stop' if emergency and on else ('pause' if on else 'resume'), {})
    if emergency and on: db.x("UPDATE jobs SET status='dead',error='emergency stop' WHERE status IN ('queued','leased')")

def grant(db, cap, scope, actor):
    if actor != 'user': raise PermissionError('only the user may grant')
    if cap in NEVER_GRANTABLE or cap not in CAPS: raise ValueError('not grantable')
    db.x('INSERT OR REPLACE INTO grants VALUES(?,?,?)', (cap, scope, now())); audit.log(db, actor, 'grant', {'cap': cap, 'scope': scope})

def revoke(db, cap, actor):
    db.x('DELETE FROM grants WHERE capability=?', (cap,)); audit.log(db, actor, 'revoke', {'cap': cap})

def check(db, cap, detail='', scope=''):
    """-> 'allow' | 'approve' | 'deny'. 'approve' creates a pending approval (idempotent per cap+detail)."""
    if paused(db): return 'deny'
    if cap not in CAPS: audit.log(db, 'mote', 'deny.unknown_cap', {'cap': cap}); return 'deny'
    minlvl, conseq = CAPS[cap]
    if get_level(db) < minlvl: audit.log(db, 'mote', 'deny.level', {'cap': cap}); return 'deny'
    if not conseq: return 'allow'
    g = db.one('SELECT scope FROM grants WHERE capability=?', (cap,))
    if g and cap not in NEVER_GRANTABLE and (g['scope'] == '' or g['scope'] == scope): return 'allow'
    ex = db.one("SELECT id,status FROM approvals WHERE capability=? AND detail=? ORDER BY created DESC", (cap, detail))
    if ex and ex['status'] == 'approved':
        db.x("UPDATE approvals SET status='used' WHERE id=?", (ex['id'],)); return 'allow'   # single use
    if not ex or ex['status'] != 'pending':
        db.x('INSERT INTO approvals(id,capability,detail,created) VALUES(?,?,?,?)', (uuid.uuid4().hex[:10], cap, detail, now()))
        audit.log(db, 'mote', 'approval.requested', {'cap': cap, 'detail': detail})
    return 'approve'

def decide(db, approval_id, ok, actor):
    if actor != 'user': raise PermissionError('only the user may decide approvals')
    db.x('UPDATE approvals SET status=?,decided=? WHERE id=? AND status=?', ('approved' if ok else 'denied', now(), approval_id, 'pending'))
    audit.log(db, actor, 'approval.decided', {'id': approval_id, 'ok': ok})
