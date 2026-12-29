import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "docs")]
from aggregator import MatrixAggregator
from make_memory_demo import build, OWNER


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
