"""SQLite (WAL) with versioned migrations. Operational state only; personal memory stays in vela-notebook."""
import sqlite3, threading, time

MIGRATIONS = [
"""
CREATE TABLE objectives(id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL, spec TEXT DEFAULT '{}',
  status TEXT DEFAULT 'active', next_run REAL, interval_s REAL DEFAULT 0, fail_count INTEGER DEFAULT 0,
  max_fail INTEGER DEFAULT 5, created REAL, updated REAL, last_result TEXT DEFAULT '');
CREATE TABLE jobs(id TEXT PRIMARY KEY, objective_id TEXT, kind TEXT NOT NULL, payload TEXT DEFAULT '{}',
  idem_key TEXT UNIQUE, status TEXT DEFAULT 'queued', attempts INTEGER DEFAULT 0, max_attempts INTEGER DEFAULT 4,
  run_at REAL, lease_until REAL DEFAULT 0, checkpoint TEXT DEFAULT '{}', error TEXT DEFAULT '', created REAL, updated REAL);
CREATE INDEX jobs_due ON jobs(status, run_at);
CREATE TABLE events(id INTEGER PRIMARY KEY, source TEXT, type TEXT, dedupe TEXT, payload TEXT, ts REAL);
CREATE TABLE notifications(id TEXT PRIMARY KEY, category TEXT, title TEXT, body TEXT, importance INTEGER, dedupe_key TEXT,
  status TEXT, reason TEXT DEFAULT '', created REAL, sent_at REAL, snooze_until REAL DEFAULT 0, attempts INTEGER DEFAULT 0,
  group_key TEXT DEFAULT '', objective_id TEXT DEFAULT '', digest INTEGER DEFAULT 0, deep_link TEXT DEFAULT '');
CREATE INDEX notif_dedupe ON notifications(dedupe_key, created);
CREATE TABLE audit(id INTEGER PRIMARY KEY, ts REAL, actor TEXT, action TEXT, detail TEXT, prev TEXT, hash TEXT);
CREATE TABLE settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE grants(capability TEXT PRIMARY KEY, scope TEXT DEFAULT '', created REAL);
CREATE TABLE approvals(id TEXT PRIMARY KEY, capability TEXT, detail TEXT, status TEXT DEFAULT 'pending', created REAL, decided REAL);
CREATE TABLE activity(id INTEGER PRIMARY KEY, state TEXT, detail TEXT, ts REAL, expires REAL);
CREATE TABLE usage(day TEXT, metric TEXT, value REAL DEFAULT 0, PRIMARY KEY(day, metric));
""",
]

class DB:
    def __init__(self, path=':memory:'):
        self.lock = threading.RLock()
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.c.execute('PRAGMA journal_mode=WAL'); self.c.execute('PRAGMA foreign_keys=ON')
        self.migrate()

    def migrate(self):
        v = self.c.execute('PRAGMA user_version').fetchone()[0]
        for i in range(v, len(MIGRATIONS)):
            self.c.execute('BEGIN')
            try:
                for stmt in MIGRATIONS[i].split(';\n'):
                    if stmt.strip(): self.c.execute(stmt)
                self.c.execute(f'PRAGMA user_version={i + 1}'); self.c.execute('COMMIT')
            except Exception:
                self.c.execute('ROLLBACK'); raise

    def x(self, sql, args=()):
        with self.lock: return self.c.execute(sql, args)

    def one(self, sql, args=()):
        return self.x(sql, args).fetchone()

    def all(self, sql, args=()):
        return self.x(sql, args).fetchall()

    def txn(self):
        return _Txn(self)

class _Txn:
    def __init__(self, db): self.db = db
    def __enter__(self): self.db.lock.acquire(); self.db.c.execute('BEGIN IMMEDIATE'); return self.db
    def __exit__(self, et, ev, tb):
        try: self.db.c.execute('ROLLBACK' if et else 'COMMIT')
        finally: self.db.lock.release()

def now(): return time.time()
