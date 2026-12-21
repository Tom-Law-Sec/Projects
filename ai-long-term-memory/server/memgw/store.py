"""SQLite+FTS5 store with in-RAM numpy vectors. Never VACUUM: FTS content table is keyed by implicit rowid."""
import collections
import contextlib
import re
import sqlite3
import threading
import time
import uuid

import numpy as np

DIM = 384
KINDS = ("decision", "fix", "gotcha", "preference", "fact", "note")
MAX_NS = 200
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS memories(
 id TEXT PRIMARY KEY, namespace TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('decision','fix','gotcha','preference','fact','note')),
 title TEXT NOT NULL, body TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '', source_client TEXT NOT NULL,
 trust TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
 status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','superseded','deleted')),
 supersedes TEXT, source_ref TEXT);
CREATE INDEX IF NOT EXISTS memories_ns ON memories(namespace, status);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(title, body, tags, content='memories');
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
 INSERT INTO memories_fts(rowid,title,body,tags) VALUES(new.rowid,new.title,new.body,new.tags); END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
 INSERT INTO memories_fts(memories_fts,rowid,title,body,tags) VALUES('delete',old.rowid,old.title,old.body,old.tags); END;
CREATE TABLE IF NOT EXISTS vectors(id TEXT PRIMARY KEY, emb BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS archive(id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, namespace TEXT NOT NULL,
 source_client TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created REAL NOT NULL,
 distilled INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS archive_sess ON archive(session_id);
CREATE TABLE IF NOT EXISTS review(id TEXT PRIMARY KEY, namespace TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
 body TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '', source_client TEXT NOT NULL, created REAL NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at REAL NOT NULL, client TEXT, action TEXT, target TEXT);
CREATE TABLE IF NOT EXISTS namespaces(name TEXT PRIMARY KEY, created REAL NOT NULL);
"""
COLS = "id,namespace,kind,title,body,tags,source_client,trust,created,updated,status,supersedes,source_ref"


def ns_key(s):
    return re.sub(r'[^a-z0-9]', '', s.lower())


class Store:
    def __init__(self, path, embedder, reranker=None):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.embedder, self.reranker = embedder, reranker
        self.lock = threading.RLock()
        self.qcache = collections.OrderedDict()
        self._load()

    # ---- vectors in RAM -------------------------------------------------
    def _load(self):
        with self.lock:
            self.dv = self.db.execute("PRAGMA data_version").fetchone()[0]
            self.ids, self.mat = {}, {}
            groups = collections.defaultdict(list)
            for r in self.db.execute("SELECT v.id,m.namespace,v.emb FROM vectors v JOIN memories m ON m.id=v.id WHERE m.status='active'"):
                groups[r[1]].append((r[0], np.frombuffer(r[2], dtype=np.float32)))
            for ns, items in groups.items():
                self.ids[ns] = [i for i, _ in items]
                self.mat[ns] = np.vstack([v for _, v in items])

    def _sync(self):  # another process (distill) may have committed
        if self.db.execute("PRAGMA data_version").fetchone()[0] != self.dv:
            self._load()

    def _vec_add(self, ns, id, v):
        if ns in self.ids:
            self.ids[ns].append(id)
            self.mat[ns] = np.vstack([self.mat[ns], v])
        else:
            self.ids[ns], self.mat[ns] = [id], v[None, :].copy()

    def _vec_del(self, id):
        for ns, ids in self.ids.items():
            if id in ids:
                i = ids.index(id)
                ids.pop(i)
                self.mat[ns] = np.delete(self.mat[ns], i, axis=0)
                return

    def embed(self, texts):
        return self.embedder(texts)

    def _qvec(self, q):
        v = self.qcache.get(q)
        if v is None:
            v = self.embed([q])[0]
            self.qcache[q] = v
            if len(self.qcache) > 512:
                self.qcache.popitem(last=False)
        else:
            self.qcache.move_to_end(q)
        return v

    @contextlib.contextmanager
    def tx(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    # ---- namespaces -----------------------------------------------------
    def add_ns(self, name):
        if name.startswith("hive:"):
            return
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO namespaces(name,created) VALUES(?,?)", (name, time.time()))

    def namespaces(self):
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT name FROM namespaces ORDER BY name")]

    def resolve_ns(self, name):
        """Existing name matching ns_key(name), else a new slug. Never inserts. ValueError if unusable."""
        if ':' in name:
            raise ValueError("bad namespace name")
        for n in self.namespaces():
            if ns_key(n) == ns_key(name):
                return n
        slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
        if len(slug) < 2 or len(slug) > 40 or ns_key(name).startswith('hive'):
            raise ValueError("bad namespace name")
        if len(self.namespaces()) >= MAX_NS:
            raise ValueError("too many namespaces")
        return slug

    def merge_ns(self, src, dst):
        with self.tx():
            n = self.db.execute("UPDATE memories SET namespace=? WHERE namespace=?", (dst, src)).rowcount
            self.db.execute("UPDATE archive SET namespace=? WHERE namespace=?", (dst, src))
            self.db.execute("UPDATE review SET namespace=? WHERE namespace=?", (dst, src))
            self.db.execute("DELETE FROM namespaces WHERE name=?", (src,))
            self.add_ns(dst)
        self._load()
        return n

    # ---- memories -------------------------------------------------------
    def add(self, namespace, kind, title, body, tags, source_client, trust, supersedes=None, source_ref=None, vec=None):
        v = vec if vec is not None else self.embed([title + "\n" + body])[0]
        id, now = uuid.uuid4().hex, time.time()
        with self.tx():
            self.add_ns(namespace)
            self.db.execute("INSERT INTO memories(%s) VALUES(?,?,?,?,?,?,?,?,?,?,'active',?,?)" % COLS,
                            (id, namespace, kind, title, body, tags, source_client, trust, now, now, supersedes, source_ref))
            self.db.execute("INSERT INTO vectors VALUES(?,?)", (id, v.astype(np.float32).tobytes()))
            if supersedes:
                self.db.execute("UPDATE memories SET status='superseded',updated=? WHERE id=? AND namespace=? AND status='active'",
                                (now, supersedes, namespace))
                self._vec_del(supersedes)
            self._vec_add(namespace, id, v.astype(np.float32))
        return id

    def get(self, id):
        r = self.db.execute("SELECT %s FROM memories WHERE id=?" % COLS, (id,)).fetchone()
        return dict(r) if r else None

    def list(self, namespace, limit=50, offset=0):
        return [dict(r) for r in self.db.execute(
            "SELECT %s FROM memories WHERE namespace=? ORDER BY created DESC LIMIT ? OFFSET ?" % COLS,
            (namespace, limit, offset))]

    def delete(self, id):
        with self.tx():
            n = self.db.execute("DELETE FROM memories WHERE id=?", (id,)).rowcount  # trigger clears FTS
            self.db.execute("DELETE FROM vectors WHERE id=?", (id,))
            self._vec_del(id)
        return n

    def max_sim(self, ns, v):
        with self.lock:
            return float((self.mat[ns] @ v).max()) if ns in self.mat and len(self.ids[ns]) else 0.0

    def search(self, q, namespaces, k=5, kinds=None):
        k = max(1, min(int(k), 20))
        self._sync()
        qv = self._qvec(q)
        ph = ",".join("?" * len(namespaces))
        words = re.findall(r"\w+", q)
        with self.lock:
            fts = []
            if words:
                match = " OR ".join('"%s"' % w for w in words)
                fts = [r[0] for r in self.db.execute(
                    "SELECT m.id FROM memories_fts JOIN memories m ON m.rowid=memories_fts.rowid "
                    "WHERE memories_fts MATCH ? AND m.status='active' AND m.namespace IN (%s) "
                    "ORDER BY bm25(memories_fts) LIMIT 50" % ph, (match, *namespaces))]
            vec = []
            for ns in namespaces:
                if ns in self.mat and len(self.ids[ns]):
                    s = self.mat[ns] @ qv
                    top = np.argsort(-s)[:50]
                    vec += [(float(s[i]), self.ids[ns][i]) for i in top]
            vec = [i for _, i in sorted(vec, reverse=True)[:50]]
            score = collections.defaultdict(float)
            for lst in (fts, vec):
                for rank, id in enumerate(lst):
                    score[id] += 1.0 / (60 + rank + 1)
            order = sorted(score, key=score.get, reverse=True)
            rows = {}
            for id in order[:50]:
                r = self.db.execute("SELECT %s FROM memories WHERE id=?" % COLS, (id,)).fetchone()
                if r and (not kinds or r["kind"] in kinds):
                    rows[id] = dict(r)
        out = [rows[i] for i in order if i in rows]
        if self.reranker and len(out) > 1:
            top = out[:20]
            sc = self.reranker(q, [r["title"] + "\n" + r["body"] for r in top])
            out = [r for _, r in sorted(zip(sc, top), key=lambda x: -x[0])] + out[20:]
        return [{"id": r["id"], "namespace": r["namespace"], "kind": r["kind"], "title": r["title"],
                 "body": r["body"][:600], "trust": r["trust"], "source_client": r["source_client"],
                 "created": r["created"]} for r in out[:k]]

    # ---- review / archive / audit --------------------------------------
    def propose(self, namespace, kind, title, body, tags, source_client):
        id = uuid.uuid4().hex
        with self.lock:
            self.db.execute("INSERT INTO review(id,namespace,kind,title,body,tags,source_client,created) VALUES(?,?,?,?,?,?,?,?)",
                            (id, namespace, kind, title, body, tags, source_client, time.time()))
        return id

    def review_list(self, status="pending"):
        return [dict(r) for r in self.db.execute("SELECT * FROM review WHERE status=? ORDER BY created", (status,))]

    def review_decide(self, id, approve):
        r = self.db.execute("SELECT * FROM review WHERE id=? AND status='pending'", (id,)).fetchone()
        if not r:
            return None
        with self.lock:
            self.db.execute("UPDATE review SET status=? WHERE id=?", ("approved" if approve else "rejected", id))
        if not approve:
            return {"status": "rejected"}
        trust = "client" if r["source_client"] == "claude-chat" else "owner"
        return {"status": "approved", "id": self.add(r["namespace"], r["kind"], r["title"], r["body"], r["tags"],
                                                     r["source_client"], trust, source_ref="review:" + id)}

    def archive_add(self, session_id, namespace, client, messages):
        now = time.time()
        with self.tx():
            self.add_ns(namespace)
            self.db.executemany("INSERT INTO archive(session_id,namespace,source_client,role,content,created) VALUES(?,?,?,?,?,?)",
                                [(session_id, namespace, client, m["role"], m["content"], now) for m in messages])
        return len(messages)

    def archive_delete(self, session_id=None, namespace=None):
        col, val = ("session_id", session_id) if session_id else ("namespace", namespace)
        with self.lock:
            return self.db.execute("DELETE FROM archive WHERE %s=?" % col, (val,)).rowcount

    def audit(self, client, action, target=""):
        with self.lock:
            self.db.execute("INSERT INTO audit(at,client,action,target) VALUES(?,?,?,?)", (time.time(), client, action, target))
