import io
import os
import tempfile
import time
import unittest
from unittest import mock

from memgw import distill
from memgw.distill import chunks
from memgw.store import Store
from tests.test_memgw import Fake


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.store = Store(self.db, Fake())
        self.sent = []  # text passed to each ask() call

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def add_rows(self, session_id, namespace, messages, created=None):
        now = time.time() if created is None else created
        self.store.db.executemany(
            "INSERT INTO archive(session_id,namespace,source_client,role,content,created) VALUES(?,?,?,?,?,?)",
            [(session_id, namespace, "claude-code", role, content, now) for role, content in messages])

    def distilled(self):
        return [r["distilled"] for r in self.store.db.execute("SELECT distilled FROM archive ORDER BY id")]

    def make_ask(self, fail_on=None, exc=RuntimeError):
        def ask(cfg, key, text, names):
            self.sent.append(text)
            if fail_on is not None and len(self.sent) == fail_on:
                raise exc("boom")
            return []
        return ask

    def run_main(self, ask):
        cfg = {"db": {"path": self.db, "models": "unused"}, "namespaces": {"allowed": ["general", "homelab"]}, "distill": {"url": "http://127.0.0.1:1/v1/chat/completions", "model": "m"}}
        with mock.patch.dict(os.environ, {"MEMGW_ROUTER_KEY": "dummy"}), \
                mock.patch.object(distill, "load_config", lambda *a, **k: cfg), \
                mock.patch.object(distill, "Embedder", lambda *a, **k: Fake()), \
                mock.patch.object(distill, "ask", ask):
            distill.main()

    # ---- namespaces ----
    def test_general_items_are_filed_by_project(self):
        self.add_rows("s1", "general", [("user", "g")])
        self.add_rows("s2", "homelab", [("user", "h")])
        self.add_rows("s3", "hive:t1", [("user", "v")])
        seen = []

        def ask(cfg, key, text, names):
            seen.append(names)
            return [{"kind": "fact", "title": text + " " + w, "body": w, "project": p}
                    for w, p in (("apple", "New Thing"), ("pear", "hive:t1"), ("plum", None), ("fig", "newthing"), ("kiwi", ["x"] * 99))]
        self.run_main(ask)
        got = {r["title"]: r["namespace"] for r in self.store.db.execute("SELECT title,namespace FROM memories")}
        self.assertEqual({k: v for k, v in got.items() if "user: g" in k}, {
            "user: g apple": "new-thing", "user: g pear": "general", "user: g plum": "general", "user: g fig": "new-thing", "user: g kiwi": "general"})
        self.assertEqual({v for k, v in got.items() if "user: h" in k}, {"homelab"})
        self.assertEqual({v for k, v in got.items() if "user: v" in k}, {"hive:t1"})
        self.assertFalse([n for names in seen for n in names if n.startswith("hive")])

    def test_folder_names_are_sent_as_data_not_instructions(self):
        sent = {}

        def post(url, headers, timeout, json):
            sent.update(json)
            return mock.Mock(json=lambda: {"choices": [{"message": {"content": "[]"}}]})
        with mock.patch.object(distill.httpx, "post", post):
            self.assertEqual(distill.ask({"distill": {"url": "u", "model": "m"}}, "k", "user: hi", ["some-folder"]), [])
        system, user = (m["content"] for m in sent["messages"])
        self.assertNotIn("some-folder", system)
        self.assertIn('"project"', system)
        self.assertNotIn("%s", system)
        self.assertIn("some-folder", user)
        self.assertTrue(user.endswith("user: hi"))

    # ---- chunks() ----
    def test_chunks_packs_and_respects_size(self):
        rows = [{"id": i, "role": "user", "content": "x" * 100} for i in range(100)]
        out = list(chunks(rows, size=1200))
        self.assertGreater(len(out), 1)
        for ids, text in out:
            self.assertLessEqual(len(text), 1200)
        self.assertEqual("\n".join(t for _, t in out), "\n".join("user: " + "x" * 100 for _ in rows))
        self.assertEqual([i for ids, _ in out for i in ids], list(range(100)))  # every id exactly once, in order

    def test_chunks_splits_long_row_without_loss(self):
        content = "".join("abcdefghij"[i % 10] for i in range(30000))
        out = list(chunks([{"id": 7, "role": "assistant", "content": content}], size=12000))
        self.assertGreater(len(out), 1)
        for ids, text in out:
            self.assertLessEqual(len(text), 12000)
            self.assertTrue(text.startswith("assistant: "))  # every piece keeps the prefix
        self.assertEqual("".join(t[len("assistant: "):] for _, t in out), content)
        self.assertEqual([ids for ids, _ in out[:-1]], [[]] * (len(out) - 1))  # only the last piece carries the id
        self.assertEqual(out[-1][0], [7])

    def test_chunks_split_row_between_short_rows(self):
        rows = [{"id": 1, "role": "user", "content": "a" * 10},
                {"id": 2, "role": "user", "content": "b" * 30000},
                {"id": 3, "role": "user", "content": "c" * 10}]
        out = list(chunks(rows, size=1200))
        self.assertEqual([i for ids, _ in out for i in ids], [1, 2, 3])
        self.assertEqual((out[0][0], out[-2][0], out[-1][0]), ([1], [2], [3]))  # split row's id rides its last piece
        self.assertEqual(sum(len(ids) for ids, _ in out[1:-2]), 0)

    # ---- main() ----
    def test_long_session_sends_every_character(self):
        ca, cb = "a" * 15000, "b" * 15000
        self.add_rows("s1", "general", [("user", ca), ("assistant", cb)])
        self.run_main(self.make_ask())
        self.assertEqual("".join(t[len("user: "):] for t in self.sent if t.startswith("user: ")), ca)
        self.assertEqual("".join(t[len("assistant: "):] for t in self.sent if t.startswith("assistant: ")), cb)
        self.assertEqual(self.distilled(), [1, 1])  # all rows distilled

    def test_failed_chunk_stops_session_and_newest_session_goes_first(self):
        self.add_rows("s1", "general", [("user", "x" * 8000), ("user", "y" * 8000), ("user", "z" * 8000)])
        self.add_rows("s2", "general", [("user", "short")])
        out = io.StringIO()
        with mock.patch("sys.stdout", new=out):
            self.run_main(self.make_ask(fail_on=3))
        self.assertEqual(len(self.sent), 3)  # s2 (newest first), s1 chunk 1, s1 chunk 2 (fails); row z never sent
        self.assertTrue(self.sent[1].startswith("user: xxx"))
        self.assertTrue(self.sent[2].startswith("user: yyy"))
        self.assertEqual(self.sent[0], "user: short")
        self.assertEqual(self.distilled(), [1, 0, 0, 1])  # only the completed chunk's row is marked
        self.assertIn("session failed: RuntimeError", out.getvalue())
        self.assertNotIn("xxx", out.getvalue())  # never print content

    def test_old_row_is_retried(self):
        self.add_rows("s1", "general", [("user", "ancient")], created=time.time() - 10 * 24 * 3600)
        self.run_main(self.make_ask())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.distilled(), [1])

    def test_row_archived_during_call_stays_undistilled(self):
        self.add_rows("s1", "general", [("user", "first")])

        def ask(cfg, key, text, names):
            self.sent.append(text)
            self.add_rows("s1", "general", [("user", "late")])  # archived while the LLM call runs
            return []

        self.run_main(ask)
        self.assertEqual([(r["content"], r["distilled"]) for r in self.store.db.execute(
            "SELECT content, distilled FROM archive ORDER BY id")], [("first", 1), ("late", 0)])

    def test_at_most_50_ask_calls_per_run(self):
        for i in range(60):
            self.add_rows("s%d" % i, "general", [("user", "row %d" % i)])
        self.run_main(self.make_ask())
        self.assertEqual(len(self.sent), 50)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM archive WHERE distilled=1").fetchone()[0], 50)


if __name__ == "__main__":
    unittest.main()
