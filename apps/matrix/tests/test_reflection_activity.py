import http.client
import importlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ("backend", "docs", "tests")]
agg = importlib.import_module("aggregator")
demo = importlib.import_module("make_memory_demo")
chat = importlib.import_module("test_chat")


class ReflectionActivity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name) / "demo"
        demo.build(directory, reflection=True)
        self.cfg = directory / "demo.json"
        self.path = directory / "data" / "cyrene_memory.db"
        self.a = agg.MatrixAggregator(self.path.parent, self.cfg)

    def test_minimal_projection(self):
        before = self.path.read_bytes()
        connect = self.a._connect

        def strict(*args):
            db = connect(*args)
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            forbidden = {"suggestion", "reason", "note", "evidence_quotes", "state_reason", "raw_ids"}
            db.set_authorizer(lambda op, table, col, *_: sqlite3.SQLITE_DENY
                              if op == sqlite3.SQLITE_READ and col in forbidden else sqlite3.SQLITE_OK)
            return db

        self.a._connect = strict
        data = self.a.reflection_activity()
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(data["batch_total"], 5)
        self.assertEqual(sum(g["count"] for g in data["groups"]), 11)
        self.assertEqual(data["control"], "stopped")
        for value in ("private-sentinel", demo.OWNER):
            self.assertNotIn(value, json.dumps(data))

    def test_scope_and_labels(self):
        with sqlite3.connect(self.path) as db:
            db.executemany("INSERT INTO reflection_auto_candidates VALUES(?,?,?,?,?,?)",
                           [(other, "fact", "high", "pending", "", "")
                            for other in (demo.OWNER.upper(), demo.OWNER+" ", "other")])
            db.execute("INSERT INTO reflection_auto_batches VALUES(?,0,'pending',1,NULL,1,NULL)",
                       (demo.OWNER.upper(),))
            db.execute("INSERT INTO reflection_auto_candidates VALUES(?,?,?,?,?,?)",
                       (demo.OWNER, "hidden", "hidden", "hidden", "", ""))
            db.execute("UPDATE reflection_auto_batches SET state='hidden',settled_at='hidden'")
        data = self.a.reflection_activity()
        self.assertNotIn("hidden", json.dumps(data))
        self.assertEqual(data["batch_total"], 5)
        self.assertEqual(sum(g["count"] for g in data["groups"]), 12)
        self.assertEqual(data["batches"][0]["state"], "other")
        self.assertIsNone(data["batches"][0]["settled"])

    def test_bounded(self):
        with sqlite3.connect(self.path) as db:
            db.executemany("INSERT INTO reflection_auto_batches VALUES(?,?,'held',1,NULL,0,NULL)",
                           [(demo.OWNER, i) for i in range(60)])
        data = self.a.reflection_activity()
        self.assertEqual(data["batch_total"], 65)
        self.assertEqual(len(data["batches"]), 30)

    def test_empty_uninitialized_and_replaced_owner(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM reflection_auto_candidates")
            db.execute("DELETE FROM reflection_auto_batches")
        data = self.a.reflection_activity()
        self.assertEqual((data["status"], data["groups"], data["batches"]), ("available", [], []))
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE reflection_auto_control SET owner=upper(owner)")
        self.assertEqual(self.a.reflection_activity()["status"], "uninitialized")
        self.cfg.write_text('{"owner_user_id":"changed"}', encoding="utf-8")
        with self.assertRaises(agg.DataSourceUnavailable):
            self.a.reflection_activity()

    def test_old_schema_partial_and_incompatible(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE reflection_auto_meta SET schema_version=2")
        with self.assertRaises(agg.DataSourceUnavailable):
            self.a.reflection_activity()
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE reflection_auto_meta")
        with self.assertRaises(agg.DataSourceUnavailable):
            self.a.reflection_activity()
        old = self.path.parent.parent.parent / "old"
        demo.build(old)
        a = agg.MatrixAggregator(old / "data", old / "demo.json")
        self.assertEqual(a.reflection_activity()["status"], "uninitialized")

    def test_http(self):
        token = "synthetic-token-123456"
        server = chat.make_server(host="127.0.0.1", port=0, static_dir=ROOT/"frontend",
                                  aggregator=self.a, token=token)
        with chat.serving(server) as port:
            def get(suffix="", auth=True):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
                self.addCleanup(c.close)
                c.request("GET", "/matrix/api/reflection/activity"+suffix,
                          headers={"Authorization": "Bearer "+token} if auth else {})
                r = c.getresponse()
                self.assertEqual(r.getheader("Cache-Control"), "no-store")
                self.assertNotIn(b"private-sentinel", r.read())
                return r.status

            self.assertEqual(get(auth=False), 401)
            self.assertEqual(get("?owner=other"), 400)
            self.assertEqual(get(), 200)
            self.path.unlink()
            self.assertEqual(get(), 503)
            self.assertFalse(self.path.exists())

    def test_inflight_revocation(self):
        token = "synthetic-token-123456"
        server = chat.make_server(host="127.0.0.1", port=0, static_dir=ROOT/"frontend",
                                  aggregator=self.a, token=token)
        original = self.a.reflection_activity

        def revoke():
            data = original()
            with server.session_lock:
                server.auth_generation += 1
            return data

        self.a.reflection_activity = revoke
        with chat.serving(server) as port:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
            self.addCleanup(c.close)
            c.request("GET", "/matrix/api/reflection/activity", headers={"Authorization": "Bearer "+token})
            r = c.getresponse()
            self.assertEqual(r.status, 403)
            self.assertEqual(json.loads(r.read()), {"ok": False, "error": "auth_revoked"})
