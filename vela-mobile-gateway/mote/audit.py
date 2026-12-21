"""Append-only, hash-chained audit log. Tamper = verify() fails."""
import hashlib, json
from .db import now

def log(db, actor, action, detail=None):
    d = json.dumps(detail or {}, sort_keys=True, default=str)
    with db.txn():
        row = db.one('SELECT hash FROM audit ORDER BY id DESC LIMIT 1')
        prev = row['hash'] if row else ''
        ts = now()
        h = hashlib.sha256(f'{prev}|{ts}|{actor}|{action}|{d}'.encode()).hexdigest()
        db.x('INSERT INTO audit(ts,actor,action,detail,prev,hash) VALUES(?,?,?,?,?,?)', (ts, actor, action, d, prev, h))

def verify(db):
    prev = ''
    for r in db.all('SELECT * FROM audit ORDER BY id'):
        h = hashlib.sha256(f"{prev}|{r['ts']}|{r['actor']}|{r['action']}|{r['detail']}".encode()).hexdigest()
        if r['prev'] != prev or r['hash'] != h: return False
        prev = h
    return True
