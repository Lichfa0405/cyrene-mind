"""Counterexamples for legacy aggregate ownership and shared fact timestamps."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from aggregator import MatrixAggregator, _iso  # noqa: E402


class AggregateExactScopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.mem = self.root / "cyrene_memory.db"
        self.core = self.root / "core.db"
        self.cfg = self.root / "demo.json"
        self.cfg.write_text(json.dumps({"owner_user_id": "Owner", "subject_id": "Subject"}))

    @staticmethod
    def _rows(db, table, ddl, rows):
        db.execute(f"CREATE TABLE {table}({ddl})")
        db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' for _ in rows[0])})", rows)

    def _fixture(self, owner_type="TEXT COLLATE NOCASE", owner="Owner", foreign="owner",
                 first_seen=True):
        # Each source uses the same legacy declared collation. Different
        # owner values with the same lexical spelling (case variation) MUST
        # not be aggregated. BLOB fixtures are kept deliberately malformed.
        own = f"user_id {owner_type}"
        with sqlite3.connect(self.mem) as db:
            for table, time_column in (
                ("event_stream", "created_at"), ("raw_logs", "created_at"),
                ("l0_profile", "updated_at"), ("l1_working", "updated_at"),
                ("l2_events", "created_at"), ("relationship_state", "updated_at"),
            ):
                self._rows(db, table, f"id INTEGER PRIMARY KEY,{own},{time_column} REAL",
                           [(1, owner, 10), (2, foreign, 99), (3, b"Owner", 100)])
            self._rows(db, "tasks", f"id INTEGER PRIMARY KEY,{own},status TEXT,updated_at REAL",
                       [(1, owner, "active", 10), (2, foreign, "done", 99)])
            self._rows(db, "reflection_batches", f"id INTEGER PRIMARY KEY,{own},state TEXT,updated_at REAL",
                       [(1, owner, "committed", 10), (2, foreign, "failed", 99)])
            self._rows(db, "archive_batches", f"id INTEGER PRIMARY KEY,{own},state TEXT,created_at REAL",
                       [(1, owner, "committed", 10), (2, foreign, "failed", 99)])
            self._rows(db, "reflection_work", f"owner {owner_type},state TEXT",
                       [(owner, "hold"), (foreign, "failed")])
            # Foreign control row first so LIMIT 1 never proves exact ownership.
            self._rows(db, "reflection_control", f"owner {owner_type},mode TEXT",
                       [(foreign, "legacy"), (owner, "off")])
            fact_ddl = f"id INTEGER PRIMARY KEY,{own},last_seen REAL"
            fact_rows = [(1, owner, 100), (2, foreign, 99)]
            if first_seen:
                fact_ddl += ",first_seen REAL"
                fact_rows = [(1, owner, 100, 10), (2, foreign, 99, 99)]
            self._rows(db, "auto_facts", fact_ddl, fact_rows)
            self._rows(db, "embeddings", "record_id INTEGER,record_type TEXT COLLATE NOCASE,updated_at REAL",
                       [(1, "event", 10), (2, "event", 99), (1, "l0", 10), (2, "l0", 99),
                        (1, "l1", 10), (2, "l1", 99), (1, "l2", 10), (2, "l2", 99),
                        (3, "event", 100), (1, "EVENT", 200), (999, "event", 999)])

    def test_memory_exact_counts_and_safe_latest(self):
        self._fixture()
        agg = MatrixAggregator(self.root, self.cfg)
        summary = agg._memory_source()
        self.assertEqual(summary["layers"], {"l0": 1, "l1": 1, "l2": 1,
                         "relationship": 1, "layers_total": 3})
        self.assertEqual(summary["streams"],
                         {"events": 1, "raw_logs": 1, "auto_facts": 1, "embeddings": 4})
        self.assertEqual(set(summary["latest_updates"].values()), {_iso(10)})

    def test_legacy_missing_first_seen_no_unsafe_fallback(self):
        self._fixture(first_seen=False)
        agg = MatrixAggregator(self.root, self.cfg)
        data = agg._memory_source()
        self.assertEqual(data["streams"]["auto_facts"], 1)
        self.assertIsNone(data["latest_updates"]["auto_facts"])

    def test_exact_task_reflection_archive_counts(self):
        self._fixture()
        agg = MatrixAggregator(self.root, self.cfg)
        self.assertEqual(agg._tasks_source(), {"active": 1, "paused": 0, "done": 0,
                         "other": 0, "total": 1, "latest_update": _iso(10)})
        reflection, archives = agg._reflection_source()
        self.assertEqual(reflection, {"mode": "off", "states": {"committed": 1},
                         "active_work": 1, "total": 1, "latest_update": _iso(10)})
        self.assertEqual(archives, {"states": {"committed": 1},
                         "total": 1, "latest_update": _iso(10)})

    def test_numeric_affinity_does_not_claim_text_owner(self):
        self.cfg.write_text(json.dumps({"owner_user_id": "01"}))
        self._fixture(owner_type="INTEGER", owner=1, foreign=2)
        agg = MatrixAggregator(self.root, self.cfg)
        data = agg._memory_source()
        self.assertTrue(all(value == 0 for value in data["streams"].values()))
        self.assertTrue(all(value == 0 for value in data["layers"].values()))
        self.assertTrue(all(value is None for value in data["latest_updates"].values()))

    def test_embedding_ids_and_discriminator_must_match_storage_types(self):
        self._fixture()
        with sqlite3.connect(self.mem) as db:
            db.execute("ALTER TABLE event_stream RENAME TO old_events")
            db.execute("CREATE TABLE event_stream(id,user_id TEXT,created_at REAL)")
            db.executemany("INSERT INTO event_stream VALUES (?,?,?)",
                           [(1, "Owner", 10), ("2", "Owner", 20), (3, "Owner", 30)])
            db.execute("DROP TABLE embeddings")
            db.execute("CREATE TABLE embeddings(record_id,record_type TEXT COLLATE NOCASE,updated_at REAL)")
            db.executemany("INSERT INTO embeddings VALUES (?,?,?)", [
                (1, "event", 10), ("1", "event", 99), (1, "EVENT", 98),
                (2, "event", 97), (3, b"event", 96), (3.0, "event", 95),
            ])
        before = hashlib.sha256(self.mem.read_bytes()).hexdigest()
        summary = MatrixAggregator(self.root, self.cfg)._memory_source()
        self.assertEqual(summary["streams"]["embeddings"], 1)
        self.assertEqual(summary["latest_updates"]["embeddings"], _iso(10))
        self.assertEqual(hashlib.sha256(self.mem.read_bytes()).hexdigest(), before)

    def test_core_explicit_exact_subject_not_memory_owner(self):
        with sqlite3.connect(self.core) as db:
            self._rows(db, "memories", "id INTEGER PRIMARY KEY,subject_id TEXT COLLATE NOCASE,kind TEXT,created_at TEXT,metadata_json TEXT",
                       [(1, "Subject", "prospective", "2026-01-01", '{"confirmation":"explicit"}'),
                        (2, "subject", "prospective", "2026-01-02", '{"confirmation":"explicit"}'),
                        (3, "Owner", "prospective", "2026-01-03", '{"confirmation":"explicit"}')])
            self._rows(db, "events", "id INTEGER PRIMARY KEY,subject_id TEXT COLLATE NOCASE,kind TEXT,created_at TEXT",
                       [(1, "Subject", "chat", "2026-01-01"), (2, "subject", "chat", "2026-01-02"),
                        (3, "Owner", "chat", "2026-01-03")])
        data = MatrixAggregator(self.root, self.cfg)._core_source()
        self.assertEqual(data["memories"], 1)
        self.assertEqual(data["events"], 1)
        self.assertEqual(data["commitments"]["confirmed"], 1)
        self.assertEqual(data["latest_memory"], "2026-01-01")
        self.assertEqual(data["latest_event"], "2026-01-01")


if __name__ == "__main__":
    unittest.main()
