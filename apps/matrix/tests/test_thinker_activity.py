import http.client
import importlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "docs"), str(ROOT / "tests")]
_aggregator = importlib.import_module("aggregator")
MatrixAggregator = _aggregator.MatrixAggregator
DataSourceUnavailable = _aggregator.DataSourceUnavailable
_demo = importlib.import_module("make_memory_demo")
build = _demo.build
OWNER = _demo.OWNER
_chat = importlib.import_module("test_chat")
serving = _chat.serving
make_server = _chat.make_server


class Activity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "demo"
        build(root, thinker=True)
        self.cfg = root / "demo.json"
        self.path = root / "data" / "thinker.db"
        self.a = MatrixAggregator(self.path.parent, self.cfg)

    def test_timeline_and_minimal_projection(self):
        before = self.path.read_bytes()
        connect = self.a._connect
        def strict(*args):
            db = connect(*args)
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            db.set_authorizer(lambda op, table, col, *_: sqlite3.SQLITE_DENY
                              if op == sqlite3.SQLITE_READ and col in ("details","payload","token")
                              else sqlite3.SQLITE_OK)
            return db
        self.a._connect = strict
        data = self.a.thinker_activity()
        self.assertEqual(before, self.path.read_bytes())
        self.assertTrue(data["demo"])
        self.assertEqual(len(data["items"]), 9)
        rows = {row["status"]:row for row in data["items"]}
        self.assertEqual(rows["queued"]["attempts"], [])
        self.assertEqual(rows["review"]["attempts"][0]["archive"], "interrupted")
        self.assertEqual([a["number"] for a in rows["completed"]["attempts"]], [2,1])
        for value in ("PRIVATE", OWNER, "demo-job-", "demo-run-"):
            self.assertNotIn(value, json.dumps(data))

    def test_case_sensitive_scope_and_unknown_labels(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE thinker_jobs SET owner=? WHERE status='completed'", (OWNER.upper(),))
            db.execute("UPDATE thinker_runs SET owner=? WHERE status='running'", (OWNER.upper(),))
            db.execute("UPDATE thinker_jobs SET status='SECRET',source='SECRET',job_type='SECRET',"
                       "recovery_reason='SECRET' WHERE status='failed'")
        data = self.a.thinker_activity()
        self.assertNotIn("completed", data["counts"])
        self.assertIsNone(data["items"][0]["attempts"][0]["archive"])
        summary = self.a._thinker_source()
        self.assertEqual((summary["jobs"],summary["attempts"],summary["archive_count"]), (8,7,8))
        self.assertNotIn("SECRET", json.dumps([data,summary]))

    def test_bounds_and_empty(self):
        with sqlite3.connect(self.path) as db:
            db.executemany("INSERT INTO thinker_jobs(job_id,owner,status,created_at) VALUES(?,?,'completed',0)",
                           [(str(n),OWNER) for n in range(75)])
            db.executemany("INSERT INTO thinker_job_attempts(job_id,attempt_no) VALUES('demo-job-0',?)",
                           [(n,) for n in range(2,9)])
        d = self.a.thinker_activity()
        self.assertEqual((len(d["items"]), sum(d["counts"].values())), (50,84))
        self.assertTrue(d["items"][0]["older_attempts"])
        self.assertEqual(len(d["items"][0]["attempts"]),5)
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM thinker_jobs")
        self.assertEqual(self.a.thinker_activity()["items"], [])

    def test_missing_and_changed_authority(self):
        self.cfg.write_text('{"owner_user_id":"other"}')
        with self.assertRaises(DataSourceUnavailable):
            self.a.thinker_activity()
        self.path.unlink()
        with self.assertRaises(DataSourceUnavailable):
            self.a.thinker_activity()
        self.assertFalse(self.path.exists())

    def test_queue_priority_and_order(self):
        with sqlite3.connect(self.path) as db:
            db.executemany("INSERT INTO thinker_jobs(job_id,owner,status,created_at,priority) "
                           "VALUES(?,?,'queued',?,?)", [("first",OWNER,1,0), ("urgent",OWNER,9,1)])
        rows = self.a.thinker_activity()["items"]
        self.assertEqual(rows[0]["status"], "running")
        self.assertGreater(rows[1]["created"], rows[2]["created"])
        self.assertLess(rows[2]["created"], rows[3]["created"])

    def test_http(self):
        token = "synthetic-token-123456"
        server = make_server(host="127.0.0.1",port=0,static_dir=ROOT/"frontend",aggregator=self.a,token=token)
        with serving(server) as port:
            def get(suffix="", auth=True):
                c = http.client.HTTPConnection("127.0.0.1",port,timeout=4)
                self.addCleanup(c.close)
                c.request("GET","/matrix/api/thinker/activity"+suffix,
                          headers={"Authorization":"Bearer "+token} if auth else {})
                r = c.getresponse()
                self.assertEqual(r.getheader("Cache-Control"),"no-store")
                r.read()
                return r.status
            self.assertEqual(get(auth=False),401)
            self.assertEqual(get("?owner=other"),400)
            self.assertEqual(get(),200)
            self.path.unlink()
            self.assertEqual(get(),503)
