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


class DispatchActivity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "demo"
        demo.build(root, dispatch=True)
        self.cfg = root / "demo.json"
        self.path = root / "data" / "agent_dispatch.db"
        self.a = self.make()

    def make(self):
        return agg.MatrixAggregator(self.path.parent, self.cfg)

    def test_projection(self):
        original = self.a._connect
        before = self.path.read_bytes()

        def strict(*args):
            db = original(*args)
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            forbidden = {"description", "model", "result_json", "claim_digest", "receipt_json"}
            db.set_authorizer(
                lambda op, table, col, *_: (
                    sqlite3.SQLITE_DENY
                    if op == sqlite3.SQLITE_READ and col in forbidden
                    else sqlite3.SQLITE_OK
                )
            )
            return db

        self.a._connect = strict
        data = self.a.dispatch_activity()
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(data["counts"], dict(queue=2, active=2, review=1, attention=1, closed=2))
        self.assertTrue(data["groups"]["review"][0]["received"])
        self.assertEqual(data["groups"]["attention"][0]["state"], "unknown")
        self.assertEqual({t["delivery"] for t in data["groups"]["active"]}, {"queued", "running"})
        self.assertEqual([a["state"] for a in data["agents"]], ["online", "stale", "offline"])
        self.assertEqual(data["groups"]["review"][0]["agent"], data["agents"][0]["tag"])
        for sentinel in ("task0", "exec0", "private-sentinel", "sample", demo.OWNER):
            self.assertNotIn(sentinel, json.dumps(data))
        self.assertEqual(data["groups"], self.a.dispatch_activity()["groups"])
        self.assertNotEqual(
            data["agents"][0]["tag"], self.make().dispatch_activity()["agents"][0]["tag"]
        )

    def test_exact_scope(self):
        with sqlite3.connect(self.path) as db:
            for owner, project in (
                ("DEMO", "sample"),
                ("demo", "Sample"),
                ("demo ", "sample"),
                ("other", "sample"),
            ):
                db.execute(
                    "INSERT INTO tasks VALUES (?,?,'foreign','running',0,0,'')", (owner, project)
                )
            db.execute(
                """INSERT INTO executors VALUES ('demo','other','["Sample"]','pull','online',1,1,'')"""
            )
            db.execute("UPDATE attempts SET project_id='Sample' WHERE task_id='task1'")
            db.execute("UPDATE result_receipts SET subject_id='Demo'")
        data = self.a.dispatch_activity()
        self.assertEqual(sum(data["counts"].values()), 8)
        self.assertEqual(len(data["agents"]), 3)
        self.assertFalse(data["groups"]["review"][0]["received"])
        self.assertIsNone(data["groups"]["active"][0]["delivery"])

    def test_disabled_and_changed_mapping(self):
        settings = json.loads(self.cfg.read_text())
        del settings["matrix_dispatch"]
        self.cfg.write_text(json.dumps(settings))
        self.path.unlink()
        self.assertEqual(self.make().dispatch_activity()["status"], "not_configured")
        self.assertRaises(agg.DataSourceUnavailable, self.a.dispatch_activity)
        self.assertFalse(self.path.exists())

    def test_inflight_scope_change(self):
        original = self.a._connect

        def change(*args):
            db = original(*args)
            settings = json.loads(self.cfg.read_text())
            settings["matrix_dispatch"]["project_id"] = "other"
            self.cfg.write_text(json.dumps(settings))
            return db

        self.a._connect = change
        self.assertRaises(agg.DataSourceUnavailable, self.a.dispatch_activity)

    def test_malformed_scope(self):
        settings = json.loads(self.cfg.read_text())
        for spec in (
            None,
            {},
            dict(settings["matrix_dispatch"], owner_user_id="other"),
            dict(settings["matrix_dispatch"], subject_id=" "),
        ):
            self.cfg.write_text(json.dumps({**settings, "matrix_dispatch": spec}))
            self.assertRaises(agg.DataSourceUnavailable, self.make().dispatch_activity)

    def test_base_only_and_empty(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE pull_jobs")
        self.assertIsNone(self.a.dispatch_activity()["groups"]["active"][0]["delivery"])
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM tasks")
            db.execute("DELETE FROM executors")
        d = self.a.dispatch_activity()
        self.assertEqual(sum(d["counts"].values()), 0)
        self.assertEqual(d["agents"], [])

    def test_bound_and_unknown(self):
        with sqlite3.connect(self.path) as db:
            db.executemany(
                "INSERT INTO tasks VALUES ('demo','sample',?,'private-sentinel',0,0,'')",
                [(f"item{i}",) for i in range(200)],
            )
            db.execute(
                "UPDATE executors SET adapter_kind='private-sentinel',heartbeat_at='private-sentinel'"
            )
        data = self.a.dispatch_activity()
        self.assertEqual(data["counts"]["attention"], 201)
        self.assertEqual(len(data["groups"]["attention"]), 40)
        self.assertNotIn("private-sentinel", json.dumps(data))

    def test_unavailable(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE meta SET value='2'")
        self.assertRaises(agg.DataSourceUnavailable, self.a.dispatch_activity)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE meta SET value='1'")
            db.execute("DROP TABLE attempts")
        self.assertRaises(agg.DataSourceUnavailable, self.a.dispatch_activity)

    def test_http(self):
        token = "synthetic-token-123456"
        server = chat.make_server(
            host="127.0.0.1", port=0, static_dir=ROOT / "frontend", aggregator=self.a, token=token
        )
        with chat.serving(server) as port:

            def get(path="/matrix/api/dispatch/activity", auth=True, cookie=False):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
                self.addCleanup(c.close)
                headers = {"Authorization": "Bearer " + token} if auth else {}
                if cookie:
                    headers = {"Cookie": "matrix_session=" + server.create_session()}
                c.request("GET", path, headers=headers)
                r = c.getresponse()
                self.assertEqual(r.getheader("Cache-Control"), "no-store")
                self.assertNotIn(b"private-sentinel", r.read())
                return r.status

            self.assertEqual(get(auth=False), 401)
            self.assertEqual(get("/dispatch.js", False), 401)
            self.assertEqual(get("/dispatch.js"), 401)
            self.assertEqual(get("/dispatch.js", cookie=True), 200)
            self.assertEqual(get("/matrix/api/dispatch/activity?project=other"), 400)
            self.assertEqual(get(), 200)
            original = self.a.dispatch_activity

            def revoke():
                data = original()
                with server.session_lock:
                    server.auth_generation += 1
                return data

            self.a.dispatch_activity = revoke
            self.assertEqual(get(), 403)
            self.path.unlink()
            self.assertEqual(get(), 503)
            self.assertFalse(self.path.exists())
