import hashlib
from pathlib import Path
import json
import os
import re
import tempfile
import time
import unittest

import jwt
import numpy as np
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from memgw.api import build_app
from memgw.auth import Auth
from memgw.config import load_config
from memgw.store import Store


class Fake:
    """Deterministic bag-of-words embedder."""

    def __call__(self, texts):
        out = np.zeros((len(texts), 384), np.float32)
        for i, t in enumerate(texts):
            for w in re.findall(r"\w+", t.lower()):
                out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % 384] += 1
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


KEY = rsa.generate_private_key(65537, 2048)
OTHER = rsa.generate_private_key(65537, 2048)
JWKS = {"keys": [{**json.loads(RSAAlgorithm.to_jwk(KEY.public_key())), "kid": "k1", "alg": "RS256", "use": "sig"}]}
TOK = {"claude-code-desktop": "tok-desk", "ada": "tok-ada", "vela": "tok-vela", "owner": "tok-owner"}
ENV = {"MEMGW_TOKEN_CLAUDE_CODE_DESKTOP": "tok-desk", "MEMGW_TOKEN_ADA": "tok-ada", "MEMGW_TOKEN_VELA": "tok-vela",
       "MEMGW_TOKEN_OWNER": "tok-owner", "MEMGW_TOKEN_OPENCODE": "",  # empty must never authenticate
       "MEMGW_CF_ID_ADA": "cid-ada", "MEMGW_CF_ID_CLAUDE_CODE_DESKTOP": "cid-desk", "MEMGW_OWNER_EMAIL": "Owner@Example.com"}


def bearer(n):
    return {"Authorization": "Bearer " + TOK[n]}


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.hive_empty, self.hive_t = os.path.join(d, "h0.toml"), os.path.join(d, "h1.toml")
        Path(self.hive_empty).write_text("targets = []\n")
        Path(self.hive_t).write_text('targets = ["t1", "t2"]\n')
        self.cfg = load_config(os.path.join(d, "none.conf"))
        self.cfg["hive_scope_path"] = self.hive_empty
        self.store = Store(os.path.join(d, "t.db"), Fake())
        self.auth = Auth(ENV, self.cfg, jwks_fetch=lambda: JWKS)
        self.i = TestClient(build_app("internal", self.store, self.auth, self.cfg))
        self.p = TestClient(build_app("public", self.store, self.auth, self.cfg))

    def tearDown(self):
        self.store.db.close()  # Windows cannot delete an open database
        self.tmp.cleanup()

    def jwt(self, key=KEY, **c):
        base = {"iss": self.cfg["cloudflare"]["issuer"], "aud": [self.cfg["cloudflare"]["aud"]], "exp": time.time() + 300}
        return {"Cf-Access-Jwt-Assertion": jwt.encode({**base, **c}, key, algorithm="RS256", headers={"kid": "k1"})}

    def store_mem(self, who="claude-code-desktop", title="alpha note", body="uniqueword zebra", ns="general"):
        r = self.i.post("/v1/memories", headers=bearer(who), json={"namespace": ns, "kind": "fact", "title": title, "body": body})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    # ---- auth ----
    def test_bearer(self):
        r = self.i.get("/v1/whoami", headers=bearer("ada"))
        self.assertEqual((r.status_code, r.json()["client"], r.json()["trust"]), (200, "ada", "agent"))
        self.assertEqual(self.i.get("/v1/whoami", headers={"Authorization": "Bearer nope"}).status_code, 401)
        self.assertEqual(self.i.get("/v1/whoami").status_code, 401)
        self.assertEqual(self.i.get("/v1/whoami", headers={"Authorization": "Bearer "}).status_code, 401)  # empty env token ignored
        self.assertEqual(self.i.post("/v1/search", json={"q": "x"}).status_code, 401)

    def test_public_rejects_bad_jwt(self):
        self.assertEqual(self.p.get("/v1/whoami").status_code, 401)
        self.assertEqual(self.p.get("/v1/whoami", headers={"Cf-Access-Jwt-Assertion": "garbage"}).status_code, 401)
        self.assertEqual(self.p.get("/v1/whoami", headers=bearer("owner")).status_code, 401)  # bearer not accepted
        self.assertEqual(self.p.get("/v1/health").status_code, 401)
        for bad in (self.jwt(key=OTHER, common_name="cid-ada"), self.jwt(common_name="cid-ada", exp=time.time() - 600),
                    self.jwt(common_name="cid-ada", aud=["wrong"]), self.jwt(common_name="cid-ada", iss="https://evil")):
            self.assertEqual(self.p.get("/v1/whoami", headers=bad).status_code, 401)

    def test_public_valid_jwt_and_mapping(self):
        r = self.p.get("/v1/whoami", headers=self.jwt(common_name="cid-ada"))
        self.assertEqual((r.status_code, r.json()["client"]), (200, "ada"))
        self.assertEqual(self.p.get("/v1/whoami", headers=self.jwt(common_name="cid-desk")).json()["client"], "claude-code-desktop")
        self.assertEqual(self.p.get("/v1/whoami", headers=self.jwt(common_name="cid-unknown")).status_code, 403)
        self.assertEqual(self.p.get("/v1/whoami", headers=self.jwt()).status_code, 403)

    def test_owner_email_is_claude_chat(self):
        r = self.p.get("/v1/whoami", headers=self.jwt(email="owner@example.com"))
        self.assertEqual((r.status_code, r.json()["client"], r.json()["scope"]), (200, "claude-chat", "save"))
        self.assertEqual(self.p.get("/v1/whoami", headers=self.jwt(email="eve@example.com")).status_code, 403)

    # ---- claude-chat ----
    def test_claude_chat_saves_directly_but_cannot_edit_or_export(self):
        h = self.jwt(email="owner@example.com")
        other = self.store_mem()
        rpc = lambda a: self.p.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": "memory_store", "arguments": {"kind": "note", "title": "Session: x", **a}}}).json()["result"]
        self.assertNotIn("isError", rpc({"namespace": "New Game", "body": "chatword quokka"}))
        self.assertTrue(rpc({"namespace": "general", "body": "b", "supersedes": other})["isError"])
        self.assertEqual(self.store.get(other)["status"], "active")
        self.cfg["hive_scope_path"] = self.hive_t
        self.assertTrue(rpc({"namespace": "hive:t1", "body": "b"})["isError"])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM memories WHERE namespace='hive:t1'").fetchone()[0], 0)
        res = self.p.post("/v1/search", headers=h, json={"q": "quokka"}).json()["results"]
        self.assertEqual((res[0]["namespace"], res[0]["trust"], res[0]["source_client"]), ("new-game", "client", "claude-chat"))
        self.assertEqual(self.i.get("/v1/review", headers=bearer("owner")).json()["review"], [])
        arch = {"session_id": "s", "namespace": "general", "messages": [{"role": "user", "content": "x"}]}
        for m, u, b in (("DELETE", "/v1/memories/" + other, None), ("DELETE", "/v1/memories/" + res[0]["id"], None), ("GET", "/v1/memories/" + other, None),
                        ("GET", "/v1/memories?namespace=general", None), ("GET", "/v1/export", None), ("GET", "/v1/review", None), ("POST", "/v1/archive", arch)):
            self.assertEqual(self.p.request(m, u, headers=h, json=b).status_code, 403, u)

    # ---- namespaces ----
    def test_namespaces_and_hive(self):
        s = lambda nss: self.i.post("/v1/search", headers=bearer("ada"), json={"q": "x", "namespaces": nss}).status_code
        self.assertEqual(s(["nope"]), 200)     # not created yet: searches every shared folder
        self.assertEqual(s(["hive-t1"]), 400)
        self.assertEqual(s(["hive:t1"]), 400)  # empty targets
        self.cfg["hive_scope_path"] = self.hive_t
        self.assertEqual(s(["hive:t1"]), 200)
        self.assertEqual(s(["hive:t1", "general"]), 400)
        self.assertEqual(s(["hive:t1", "hive:t2"]), 400)
        self.assertEqual(s(["hive:t3"]), 400)
        self.assertEqual(s(["general", "homelab"]), 200)
        self.assertEqual(self.i.post("/v1/memories", headers=bearer("ada"), json={
            "namespace": "hive:zzz", "kind": "fact", "title": "t", "body": "b"}).status_code, 400)

    def post_mem(self, ns, who="ada", body="walrus", **kw):
        return self.i.post("/v1/memories", headers=bearer(who), json={"namespace": ns, "kind": "fact", "title": "t", "body": body, **kw})

    def found(self, q, *nss):
        r = self.i.post("/v1/search", headers=bearer("ada"), json={"q": q, "namespaces": list(nss) or None})
        self.assertEqual(r.status_code, 200, r.text)
        return [(m["namespace"], m["body"]) for m in r.json()["results"] if q in m["body"]]

    def test_namespace_spelling_variants_share_one_folder(self):
        before = self.store.namespaces()
        for n in ("project-b", "project-b", "project-b", "Project B", "project_b"):
            r = self.post_mem(n).json()
            self.assertEqual((r["namespace"], r["created_namespace"]), ("project-b", False))
        self.assertEqual(self.store.namespaces(), before)

    def test_new_namespace_is_created_and_found(self):
        r = self.post_mem("Bowel Box").json()
        self.assertEqual((r["namespace"], r["created_namespace"]), ("bowel-box", True))
        self.assertFalse(self.post_mem("bowelbox", body="other").json()["created_namespace"])
        hit = [("bowel-box", "walrus")]
        self.assertEqual(self.found("walrus"), hit)
        self.assertEqual(self.found("walrus", "general"), hit)      # clients that only know "general" still see it
        self.assertEqual(self.found("walrus", "BowelBox"), hit)
        self.assertEqual(self.found("walrus", "homelab"), [])
        t = self.i.post("/mcp", headers=bearer("ada"), json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()["result"]["tools"]
        props = {x["name"]: x["inputSchema"]["properties"] for x in t}
        for n in ("memory_search", "memory_store", "memory_archive"):
            self.assertIn("project-b", props[n]["namespace"]["description"])
            self.assertNotIn("bowel-box", json.dumps(t))      # client-created names are untrusted: never in tool metadata
        names = {x["name"]: x["memories"] for x in self.i.get("/v1/namespaces", headers=bearer("ada")).json()["namespaces"]}
        self.assertEqual((names["bowel-box"], names["homelab"]), (2, 0))

    def test_hive_never_leaks_into_shared_search(self):
        self.cfg["hive_scope_path"] = self.hive_t
        r = self.post_mem("hive:t1", body="secretword").json()
        self.assertFalse(r["created_namespace"])
        self.assertEqual(len(self.found("secretword", "hive:t1")), 1)
        for nss in ((), ("general",), ("brand-new",), ("homelab",)):
            self.assertEqual(self.found("secretword", *nss), [])
        self.assertFalse([n for n in self.store.namespaces() if n.startswith("hive")])
        self.assertNotIn("hive", self.i.get("/v1/namespaces", headers=bearer("owner")).text)

    def test_bad_names_rejected_everywhere_on_write(self):
        before = self.store.namespaces()
        for n in ("hive-x", "Hive:x", "hive:unknown", " hive:x", "hive x", "h-ive", "a:b", "a", "", "---", "x" * 60):
            self.assertEqual(self.post_mem(n).status_code, 400, n)
            self.assertEqual(self.i.post("/v1/archive", headers=bearer("ada"), json={
                "session_id": "s", "namespace": n, "messages": [{"role": "user", "content": "x"}]}).status_code, 400, n)
            self.assertEqual(self.i.post("/v1/propose", headers=bearer("ada"), json={
                "namespace": n, "kind": "fact", "title": "t", "body": "b"}).status_code, 400, n)
        self.assertEqual(self.store.namespaces(), before)

    def test_namespace_limit(self):
        for i in range(250): self.store.add_ns("n%d" % i)
        self.assertEqual(self.post_mem("one-more").status_code, 400)
        self.assertEqual(self.post_mem("n7").status_code, 200)

    def test_unknown_name_never_widens_list_export_or_delete(self):
        self.store_mem()
        self.i.post("/v1/archive", headers=bearer("ada"), json={"session_id": "s", "namespace": "general", "messages": [{"role": "user", "content": "x"}]})
        for m, u in (("GET", "/v1/memories?namespace=nope"), ("GET", "/v1/export?namespace=nope"), ("DELETE", "/v1/archive?namespace=nope")):
            self.assertEqual(self.i.request(m, u, headers=bearer("owner")).status_code, 400, u)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM archive").fetchone()[0], 1)

    def test_proposed_folder_appears_only_on_approval(self):
        h = self.jwt(email="owner@example.com")
        r = self.p.post("/v1/propose", headers=h, json={"namespace": "New Game", "kind": "fact", "title": "t", "body": "narwhal"}).json()
        self.assertEqual(r["namespace"], "new-game")
        self.assertNotIn("new-game", self.store.namespaces())
        self.i.post("/v1/review/%s/approve" % r["review_id"], headers=bearer("owner"))
        self.assertIn("new-game", self.store.namespaces())
        self.assertEqual(self.found("narwhal", "new-game"), [("new-game", "narwhal")])

    def test_merge_namespace(self):
        self.post_mem("bowelbox")
        m = lambda src, dst, who="owner": self.i.post("/v1/namespaces/%s/merge/%s" % (src, dst), headers=bearer(who))
        self.assertEqual(m("bowelbox", "project-b", "ada").status_code, 403)
        self.cfg["hive_scope_path"] = self.hive_t
        for a, b in (("general", "homelab"), ("bowelbox", "bowelbox"), ("bowelbox", "hive:t1"), ("hive:t1", "homelab"), ("nope", "homelab")):
            self.assertEqual(m(a, b).status_code, 400, (a, b))
        self.assertEqual(m("bowelbox", "project-b").json(), {"moved": 1, "namespace": "project-b"})
        self.assertNotIn("bowelbox", self.store.namespaces())
        self.assertEqual(self.found("walrus", "project-b"), [("project-b", "walrus")])

    def test_get_mem_hive_scope(self):
        self.cfg["hive_scope_path"] = self.hive_t
        mid = self.store_mem(who="ada", ns="hive:t1")
        self.assertEqual(self.i.get("/v1/memories/" + mid, headers=bearer("ada")).status_code, 200)
        self.cfg["hive_scope_path"] = self.hive_empty
        self.assertEqual(self.i.get("/v1/memories/" + mid, headers=bearer("ada")).status_code, 400)
        self.assertEqual(self.i.get("/v1/memories/" + mid, headers=bearer("owner")).status_code, 200)

    # ---- store behaviour ----
    def test_delete_removes_fts_and_vectors(self):
        mid = self.store_mem()
        q = lambda: self.i.post("/v1/search", headers=bearer("ada"), json={"q": "uniqueword"}).json()["results"]
        self.assertEqual([r["id"] for r in q()], [mid])
        self.assertEqual(self.i.delete("/v1/memories/" + mid, headers=bearer("vela")).status_code, 403)  # not own
        self.assertEqual(self.i.delete("/v1/memories/" + mid, headers=bearer("owner")).status_code, 200)
        self.assertEqual(q(), [])
        db = self.store.db
        self.assertEqual(db.execute("SELECT count(*) FROM memories_fts WHERE memories_fts MATCH 'uniqueword'").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT count(*) FROM vectors").fetchone()[0], 0)
        self.assertEqual(sum(len(v) for v in self.store.ids.values()), 0)
        self.assertEqual(sum(len(m) for m in self.store.mat.values()), 0)

    def test_search_k_and_provenance(self):
        for n in range(10):
            self.store_mem(title="note %d" % n, body="shared topic number %d" % n)
        r = self.i.post("/v1/search", headers=bearer("vela"), json={"q": "shared topic", "k": 3}).json()
        self.assertTrue(r["untrusted_data"])
        self.assertEqual(len(r["results"]), 3)
        for it in r["results"]:
            self.assertEqual(set(it), {"id", "namespace", "kind", "title", "body", "trust", "source_client", "created"})
            self.assertEqual((it["source_client"], it["trust"], it["namespace"]), ("claude-code-desktop", "client", "general"))
        self.assertLessEqual(len(self.i.post("/v1/search", headers=bearer("vela"), json={"q": "shared", "k": 999}).json()["results"]), 20)

    def test_project_search_includes_general(self):
        mid = self.store_mem(body="sharedacross zebra")   # stored in general
        r = self.i.post("/v1/search", headers=bearer("vela"), json={"q": "zebra", "namespaces": ["vela"]}).json()["results"]
        self.assertEqual([x["id"] for x in r], [mid])

    def test_hostile_query_and_supersede(self):
        a = self.store_mem(body="old fact kiwi")
        self.assertEqual(self.i.post("/v1/search", headers=bearer("ada"), json={"q": "it's \"x\" -y: AND (kiwi"}).status_code, 200)
        self.i.post("/v1/memories", headers=bearer("ada"), json={"namespace": "general", "kind": "fact", "title": "new", "body": "new fact kiwi",
                                                                  "supersedes": a})
        ids = [r["id"] for r in self.i.post("/v1/search", headers=bearer("ada"), json={"q": "kiwi"}).json()["results"]]
        self.assertNotIn(a, ids)
        self.assertEqual(len(ids), 1)

    def test_new_clients(self):
        for label in ("codex", "gemini", "local-model"):
            env = {"MEMGW_TOKEN_" + label.upper().replace("-", "_"): "fixture"}
            auth = Auth(env, self.cfg)
            with TestClient(build_app("internal", self.store, auth, self.cfg)) as app:
                def rpc(method, **params):
                    return app.post("/mcp", headers={"Authorization": "Bearer fixture"},
                                    json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).json()["result"]
                names = {t["name"] for t in rpc("tools/list")["tools"]}
                self.assertNotIn("memory_archive", names)
                info = rpc("tools/call", name="memory_whoami")
                self.assertEqual(json.loads(info["content"][0]["text"])["client"], label)
                saved = rpc("tools/call", name="memory_store", arguments={
                    "namespace": "general", "kind": "decision", "title": "Test", "body": "sample"})
                self.assertTrue(json.loads(saved["content"][0]["text"])["verified"])
                self.assertTrue(rpc("tools/call", name="memory_archive", arguments={
                    "namespace": "general", "session_id": "test", "messages": []})["isError"])

    def test_mcp(self):
        rpc = lambda m, **kw: self.i.post("/mcp", headers=bearer("ada"), json={"jsonrpc": "2.0", "id": 1, "method": m, **kw})
        self.assertEqual(self.i.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code, 401)
        self.assertEqual(self.i.post("/mcp", headers=bearer("ada"), json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code, 202)
        self.assertEqual(rpc("initialize", params={"protocolVersion": "2025-03-26"}).json()["result"]["serverInfo"]["name"], "memgw")
        self.assertEqual(len(rpc("tools/list").json()["result"]["tools"]), 5)
        self.store_mem()
        r = rpc("tools/call", params={"name": "memory_search", "arguments": {"q": "uniqueword"}}).json()["result"]
        self.assertEqual(len(json.loads(r["content"][0]["text"])["results"]), 1)


if __name__ == "__main__":
    unittest.main()
