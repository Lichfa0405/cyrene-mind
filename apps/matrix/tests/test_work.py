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
MatrixAggregator = importlib.import_module("aggregator").MatrixAggregator
_chat = importlib.import_module("test_chat")
serving = _chat.serving
make_server = _chat.make_server
_demo = importlib.import_module("make_memory_demo")
build = _demo.build
OWNER = _demo.OWNER


class WorkScope(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "demo"
        build(root, work=True)
        self.db = root / "data"
        self.cfg = root / "demo.json"
        self.a = MatrixAggregator(self.db, self.cfg)
        self.pilot = self.db / "pilot_projects_qq_canary.db"

    def test_separate_aggregates(self):
        data = self.a.tasks_summary()
        self.assertEqual(data["tasks"]["total"],26)
        self.assertEqual(data["tasks"]["active"],23)
        self.assertEqual(data["tasks"]["other"],1)
        p = data["projects"]
        self.assertEqual((p["projects"],p["with_versions"],p["state_versions"]), (2,1,2))
        for secret in [OWNER,"hidden-other","展览筹备","展位","sample"]:
            self.assertNotIn(secret,json.dumps(data,ensure_ascii=False))

    def test_ambiguous_writer_excluded(self):
        with sqlite3.connect(self.pilot) as db:
            db.executescript("""
              ALTER TABLE binding_events RENAME TO old;
              CREATE TABLE binding_events AS SELECT * FROM old;
              INSERT INTO binding_events VALUES ('ok','sample','unrelated','one');
            """)
        self.assertEqual(self.a._projects_source()["state_versions"],0)

    def test_collation_does_not_change_scope(self):
        with sqlite3.connect(self.pilot) as db:
            db.executescript("""
              ALTER TABLE projects RENAME TO old;
              CREATE TABLE projects(project_key TEXT COLLATE NOCASE,owner_namespace TEXT COLLATE NOCASE,
                                    owner_account TEXT COLLATE NOCASE);
              INSERT INTO projects SELECT * FROM old;
              INSERT INTO projects VALUES ('wrong','SAMPLE','demo-owner'),('foreign','sample','DEMO-OWNER');
              INSERT INTO state_versions VALUES ('ONE','ok'),('one','OK');
            """)
        p = self.a._projects_source()
        self.assertEqual((p["projects"],p["state_versions"]),(2,2))

    def test_pilot_failure_keeps_task_counts(self):
        self.pilot.unlink()
        data = self.a.tasks_summary()
        self.assertEqual(data["projects"]["status"],"unavailable")
        self.assertEqual(data["tasks"]["active"],23)

    def test_authorized_work_pages_and_detail(self):
        token = "synthetic-matrix-test-only"
        server = make_server(host="127.0.0.1", port=0, static_dir=ROOT/"frontend",
                             aggregator=self.a, token=token, secure_cookie=True,
                             memory_body_enabled=True)
        with serving(server) as port:
            def post(action, body):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request("POST", "/matrix/api/memory-center/"+action,
                                 json.dumps(body).encode(), {"Authorization": "Bearer "+token,
                                                             "Content-Type": "application/json"})
                    res = conn.getresponse()
                    raw = res.read()
                    self.assertEqual(res.status, 200)
                    self.assertNotIn(b"hidden-other", raw)
                    return json.loads(raw)
                finally:
                    conn.close()

            query = dict(kind="tasks", pagination="cursor", limit=20, q="")
            first = post("search", query)
            self.assertEqual((first["total"], len(first["items"])), (26, 20))
            self.assertTrue(all(x["category"] == "tasks" for x in first["items"]))
            query.update(q="展览筹备", task_status="active")
            first = post("search", query)
            second = post("search", dict(query, cursor=first["next_cursor"]))
            self.assertEqual((first["total"], len(first["items"]), len(second["items"])), (22,20,2))
            self.assertFalse(second["has_more"])
            rows = first["items"] + second["items"]
            self.assertEqual(len({r["id"] for r in rows}), 22)
            self.assertTrue(all(r["record_type"] == "active" for r in rows))
            item = post("detail", dict(kind="tasks", id=second["items"][0]["id"]))["item"]
            self.assertIn("展览筹备", item["content"])
            self.assertIn("核对展签与展位", item["content"])

    def test_pilot_unavailable_keeps_authorized_task_http(self):
        """Pilot DB missing must not block authorized task reads, pagination or detail."""
        self.pilot.unlink()
        token = "synthetic-matrix-test-only"
        server = make_server(host="127.0.0.1", port=0, static_dir=ROOT/"frontend",
                             aggregator=self.a, token=token, secure_cookie=True,
                             memory_body_enabled=True)
        with serving(server) as port:
            def request(method, path, body=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    headers = {"Authorization": "Bearer " + token,
                               "Content-Type": "application/json"}
                    payload = json.dumps(body).encode() if body is not None else None
                    conn.request(method, path, payload, headers)
                    res = conn.getresponse()
                    raw = res.read()
                    self.assertEqual(res.status, 200)
                    self.assertNotIn(b"hidden-other", raw)
                    return json.loads(raw)
                finally:
                    conn.close()

            summary = request("GET", "/matrix/api/tasks/summary")
            self.assertEqual(summary["projects"]["status"], "unavailable")
            self.assertEqual(summary["tasks"]["total"], 26)
            first = request("POST", "/matrix/api/memory-center/search",
                            dict(kind="tasks", pagination="cursor", limit=20, q=""))
            self.assertEqual((first["total"], len(first["items"])), (26, 20))
            self.assertTrue(all(x["category"] == "tasks" for x in first["items"]))
            query = dict(kind="tasks", pagination="cursor", limit=20, q="展览筹备",
                         task_status="active")
            page1 = request("POST", "/matrix/api/memory-center/search", query)
            page2 = request("POST", "/matrix/api/memory-center/search",
                            dict(query, cursor=page1["next_cursor"]))
            self.assertEqual((page1["total"], len(page1["items"]), len(page2["items"])),
                             (22, 20, 2))
            self.assertFalse(page2["has_more"])
            self.assertEqual(len({r["id"] for r in page1["items"] + page2["items"]}), 22)
            detail = request("POST", "/matrix/api/memory-center/detail",
                             dict(kind="tasks", id=page2["items"][0]["id"]))["item"]
            self.assertIn("展览筹备", detail["content"])
            self.assertIn("核对展签与展位", detail["content"])
            foreign = request("POST", "/matrix/api/memory-center/search",
                              dict(kind="tasks", pagination="cursor", limit=20, q="hidden-other"))
            self.assertEqual(foreign["total"], 0)
