"""Persistent job queue: leases, idempotency keys, exponential backoff, dead letter, checkpoints."""
import json, uuid
from .db import now

BACKOFF_BASE, BACKOFF_CAP = 30, 3600

def enqueue(db, kind, payload=None, objective_id='', idem_key=None, run_at=None, max_attempts=4):
    jid = uuid.uuid4().hex[:12]
    try:
        db.x('INSERT INTO jobs(id,objective_id,kind,payload,idem_key,run_at,max_attempts,created,updated) VALUES(?,?,?,?,?,?,?,?,?)',
             (jid, objective_id, kind, json.dumps(payload or {}), idem_key, run_at or now(), max_attempts, now(), now()))
        return jid
    except Exception as e:  # unique idem_key -> already enqueued
        if 'UNIQUE' in str(e):
            r = db.one('SELECT id FROM jobs WHERE idem_key=?', (idem_key,)); return r['id']
        raise

def lease(db, lease_s=120, t=None):
    t = t or now()
    with db.txn():
        r = db.one("SELECT * FROM jobs WHERE (status='queued' AND run_at<=?) OR (status='leased' AND lease_until<?) "
                   "ORDER BY run_at LIMIT 1", (t, t))
        if not r: return None
        if r['attempts'] >= r['max_attempts']:   # crash-looping lease: bury it
            db.x("UPDATE jobs SET status='dead',error='max attempts (lease expiry)',updated=? WHERE id=?", (t, r['id']))
            return None
        db.x("UPDATE jobs SET status='leased',attempts=attempts+1,lease_until=?,updated=? WHERE id=?", (t + lease_s, t, r['id']))
        return db.one('SELECT * FROM jobs WHERE id=?', (r['id'],))

def checkpoint(db, jid, data):
    db.x('UPDATE jobs SET checkpoint=?,updated=? WHERE id=?', (json.dumps(data), now(), jid))

def complete(db, jid):
    db.x("UPDATE jobs SET status='done',updated=? WHERE id=?", (now(), jid))

def fail(db, job, err, t=None):
    t = t or now()
    if job['attempts'] >= job['max_attempts']:
        db.x("UPDATE jobs SET status='dead',error=?,updated=? WHERE id=?", (str(err)[:500], t, job['id'])); return 'dead'
    delay = min(BACKOFF_CAP, BACKOFF_BASE * 2 ** (job['attempts'] - 1))
    db.x("UPDATE jobs SET status='queued',run_at=?,error=?,updated=? WHERE id=?", (t + delay, str(err)[:500], t, job['id']))
    return 'retry'
