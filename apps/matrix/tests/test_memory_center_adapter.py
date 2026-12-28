"""Independent Matrix adapter tests against synthetic public Memory schema."""
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from aggregator import DataSourceUnavailable
from memory_center import MAX_DETAIL, PREVIEW, MemoryCenter

DDL = """
CREATE TABLE event_stream(id INTEGER PRIMARY KEY,session TEXT,user_id TEXT COLLATE NOCASE,kind TEXT,role TEXT,
 content TEXT,sha256 TEXT,ref TEXT,source TEXT,created_at REAL);
CREATE TABLE raw_logs(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,role TEXT,content TEXT,created_at REAL,
 expires_at REAL,is_reflected INTEGER);
CREATE TABLE l0_profile(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,category TEXT,key TEXT,value TEXT,
 confidence REAL,created_at REAL,updated_at REAL);
CREATE TABLE l1_working(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,key TEXT,value TEXT,updated_at REAL);
CREATE TABLE l2_events(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,event_time REAL,content TEXT,
 created_at REAL,entities TEXT,sentiment TEXT,tags TEXT,importance REAL,emotion_note TEXT);
CREATE TABLE relationship_state(user_id TEXT COLLATE NOCASE,stage TEXT,recent_mood TEXT,updated_at REAL);
CREATE TABLE tasks(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,title TEXT,status TEXT,summary TEXT,
 created_at REAL,updated_at REAL);
CREATE TABLE auto_facts(id INTEGER PRIMARY KEY,kind TEXT,value TEXT,surface TEXT,session TEXT,
 user_id TEXT COLLATE NOCASE,role TEXT,event_id INTEGER,hits INTEGER,first_seen REAL,last_seen REAL);
CREATE TABLE reflection_batches(batch_id TEXT PRIMARY KEY,user_id TEXT COLLATE NOCASE,
 raw_ids TEXT,content_hash TEXT,state TEXT,error TEXT,created_at REAL,updated_at REAL);
CREATE TABLE archive_batches(archive_id TEXT PRIMARY KEY,user_id TEXT COLLATE NOCASE,source_kind TEXT,source_ids TEXT,
 payload_sha256 TEXT,zip_path TEXT,state TEXT,created_at REAL,committed_at REAL);
CREATE TABLE reflection_raw_event_links(raw_id INTEGER,event_id INTEGER,owner TEXT COLLATE NOCASE,
 raw_sha256 TEXT,event_sha256 TEXT);
CREATE TABLE reflection_work(owner TEXT COLLATE NOCASE,request_id TEXT,mode TEXT,epoch INTEGER,token TEXT,
 expires_at REAL,manifest TEXT,raw_ids TEXT,event_ids TEXT,state TEXT,hold_reason TEXT);
CREATE TABLE reflection_source_items(raw_id INTEGER, owner TEXT, request_id TEXT,state TEXT);
CREATE TABLE reflection_authority_meta(schema_version INTEGER,database_id TEXT,singleton INTEGER);
"""


def dt(s):
    return datetime.fromisoformat(s).replace(tzinfo=UTC).timestamp()


OWNER = "Fixture-Owner"
OTHER = "fixture-owner"
TIME = dt("2026-01-02T23:59:59")


def digest(value, compact=False, ascii=False):
    kwargs = {"sort_keys": True, "ensure_ascii": ascii}
    if compact:
        kwargs.update(separators=(",", ":"))
    return hashlib.sha256(json.dumps(value, **kwargs).encode()).hexdigest()


class MatrixMemoryCenterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="matrix?test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "cyrene_memory.db"
        with self.conn() as c:
            c.executescript(DDL)
            self.insert_pair(c, "event_stream", ("id", "session", "user_id", "kind", "role", "content",
                             "sha256", "ref", "source", "created_at"),
                             [1, "synthetic-session", OWNER, "chat", "user", "hello literal %_ own-value",
                              "synthetic", "/must/not/expose", "live", TIME],
                             [2, "foreign-session", OTHER, "chat", "assistant", "FOREIGN SECRET foreign-value",
                              "synthetic", "foreign-ref", "foreign-source", TIME])
            self.insert_pair(c, "raw_logs", ("id", "user_id", "role", "content", "created_at", "expires_at", "is_reflected"),
                             [7, OWNER, "user", "hello literal %_ own-value", TIME, TIME + 100, 0],
                             [8, OTHER, "assistant", "FOREIGN SECRET", TIME, None, 0])
            self.insert_pair(c, "l0_profile", ("id", "user_id", "category", "key", "value", "created_at", "updated_at"),
                             [1, OWNER, "profile", "key", "hello l0", TIME, TIME + 60],
                             [2, OTHER, "profile", "key", "FOREIGN SECRET", TIME, TIME])
            self.insert_pair(c, "l1_working", ("id", "user_id", "key", "value", "updated_at"),
                             [1, OWNER, "key", "hello l1", TIME], [2, OTHER, "key", "FOREIGN SECRET", TIME])
            self.insert_pair(c, "l2_events", ("id", "user_id", "content", "event_time", "created_at"),
                             [1, OWNER, "hello l2", TIME - 60, TIME], [2, OTHER, "FOREIGN SECRET", TIME, TIME])
            self.insert_pair(c, "tasks", ("id", "user_id", "title", "status", "summary", "created_at", "updated_at"),
                             [1, OWNER, "task", "active", "hello task", TIME, TIME + 120],
                             [2, OTHER, "FOREIGN SECRET", "done", "FOREIGN SECRET", TIME, TIME])
            self.insert_pair(c, "relationship_state", ("user_id", "stage", "recent_mood", "updated_at"),
                             [OWNER, "hello", "calm", TIME], [OTHER, "FOREIGN SECRET", "bad", TIME])
            self.insert_pair(c, "auto_facts", ("id", "kind", "value", "surface", "session", "user_id", "event_id"),
                             [1, "file", "own-value", "CONTAMINATED SURFACE", "foreign-session", OWNER, 1],
                             [2, "file", "foreign-value", "FOREIGN SECRET", "foreign-session", OWNER, 2],
                             [3, "file", "own-value", "FOREIGN SECRET", "foreign-session", OTHER, 1],
                             [4, "file", "fabricated", "FOREIGN SECRET", "", OWNER, 1],
                             [5, "file", "own-value", "FOREIGN SECRET", "", OWNER, None])
            raw = dict(c.execute("SELECT * FROM raw_logs WHERE id=7").fetchone())
            event = dict(c.execute("SELECT * FROM event_stream WHERE id=1").fetchone())
            del raw["is_reflected"]
            c.execute("INSERT INTO reflection_raw_event_links VALUES (?,?,?,?,?)",
                      (7, 1, OWNER, digest(raw, compact=True, ascii=True), digest(event, compact=True, ascii=True)))
            content_hash = digest([[7, raw["role"], raw["content"]]])
            self.insert_pair(c, "reflection_batches", ("batch_id", "user_id", "raw_ids", "content_hash", "state", "error",
                             "created_at", "updated_at"), ["b1", OWNER, "7", content_hash, "committed", "secret-error", TIME, TIME],
                             ["b2", OTHER, "8", "wrong", "failed", "FOREIGN SECRET", TIME, TIME])
            archived_row = dict(c.execute("SELECT * FROM raw_logs WHERE id=7").fetchone())
            self.insert_pair(c, "archive_batches", ("archive_id", "user_id", "source_kind", "source_ids",
                             "payload_sha256", "zip_path", "state", "created_at", "committed_at"),
                             ["a1", OWNER, "raw_logs", "7", digest([archived_row]), "/private/secret.zip", "candidate", TIME, None],
                             ["a2", OTHER, "raw_logs", "8", "wrong", "/foreign", "committed", TIME, TIME],
                             ["a3", OWNER, "raw_logs", "99", "wrong", "/private/absent.zip", "committed", TIME, TIME])
            manifest = json.dumps([{"database_id":"fixture-db","owner":OWNER,"raw_id":7,
                                    "sha256":digest(raw,compact=True),"event_id":1,
                                    "event_sha256":digest(event,compact=True)}])
            c.execute("INSERT INTO reflection_authority_meta VALUES (1,'fixture-db',1)")
            self.insert_pair(c, "reflection_work", ("owner", "request_id", "mode", "state", "token", "manifest", "raw_ids","event_ids"),
                             [OWNER, "r1", "thinker_review", "reviewed", "LEASE SECRET", manifest,"[7]","[1]"],
                             [OTHER, "r1", "legacy", "hold", "FOREIGN SECRET", manifest,"[8]","[]"])
            c.execute("INSERT INTO reflection_source_items VALUES (7, ?, 'r1', 'reviewed')", (OWNER,))
        self.center = MemoryCenter(self.root, OWNER)

    def conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def insert_pair(conn, table, columns, *rows):
        conn.executemany(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join(['?'] * len(columns))})", rows)

    def test_all_categories_exact_owner(self):
        out = self.center.records(limit=100)
        self.assertEqual(len(out["categories"]), 11)
        self.assertEqual(out["total"], 12)
        self.assertEqual(len(out["items"]), 12)
        counts = {item["category"]: item["count"] for item in out["categories"]}
        self.assertEqual(counts["archives"], 2)
        self.assertEqual(counts["auto_facts"], 1)
        self.assertTrue(all(cat["available"] for cat in out["categories"]))
        self.assertNotIn("FOREIGN SECRET", json.dumps(out))
        self.assertNotIn("CONTAMINATED SURFACE", json.dumps(out))
        self.assertNotIn("foreign-source", out["sources"])
        self.assertNotIn("LEASE SECRET", json.dumps(out))

    def test_missing_table_distinct_from_empty_and_view_rejected(self):
        with self.conn() as c:
            c.execute("DROP TABLE l0_profile")
            c.execute("CREATE VIEW l0_profile AS SELECT id,user_id,'fake' category,'fake' key,'fake' value,created_at,created_at updated_at FROM event_stream")
            c.execute("DELETE FROM l1_working WHERE user_id COLLATE BINARY=?", (OWNER,))
        result = self.center.records(kind="l0")
        by = {i["category"]: i for i in result["categories"]}
        self.assertFalse(by["l0"]["available"])
        self.assertIsNone(by["l0"]["count"])
        self.assertTrue(by["l1"]["available"])
        self.assertEqual(by["l1"]["count"], 0)

    def test_read_only_and_missing_db_no_creation(self):
        before = self.path.read_bytes()
        self.center.records()
        self.center.detail("event_stream", 1)
        self.center.capabilities()
        self.assertEqual(self.path.read_bytes(), before)
        missing = self.root / "missing"
        missing.mkdir()
        with self.assertRaises(DataSourceUnavailable):
            MemoryCenter(missing, OWNER).records()
        self.assertFalse((missing / "cyrene_memory.db").exists())

    def test_literal_filter_and_unknown_subject(self):
        self.assertEqual(self.center.records(q="%_", kind="event_stream")["total"], 1)
        self.assertEqual(self.center.records(q="HELLO", kind="event_stream")["total"], 1)
        self.assertEqual(self.center.records(q="' OR 1=1 --")["total"], 0)
        self.assertEqual(self.center.records(q="FOREIGN SECRET")["total"], 0)
        self.assertEqual(self.center.records(source="foreign-source")["total"], 0)
        with self.assertRaises(ValueError):
            MemoryCenter(self.root, "")
        with self.assertRaises(TypeError):
            self.center.records(user_id=OTHER)

    def test_date_range_boundary(self):
        with self.conn() as c:
            c.execute("INSERT INTO event_stream(id,user_id,role,content,kind,source,created_at) VALUES(3,?,'assistant','later','chat','import',?)", (OWNER, TIME + 1))
        self.assertEqual(self.center.records(kind="event_stream", start="2026-01-02", end="2026-01-02")["total"], 1)
        self.assertEqual(self.center.records(kind="event_stream",start="2026-01-02",end="2026-01-03")["total"],2)
        self.assertEqual(self.center.records(kind="event_stream",start="2026-01-02T23:59:59Z",end="2026-01-02T23:59:59Z")["total"],1)
        self.assertEqual(self.center.records(kind="reflection_work",start="2026-01-02")["total"],0)
        self.assertEqual(self.center.detail("l2",1)["event_time"],datetime.fromtimestamp(TIME-60,UTC).isoformat())

    def test_stable_pagination(self):
        all_items = self.center.records(limit=100)["items"]
        collected = []
        for page in range(1, 7):
            res = self.center.records(page=page, limit=2)
            self.assertEqual(res["total"], len(all_items))
            collected.extend(res["items"])
        self.assertEqual(collected, all_items)
        self.assertEqual(len({(item["category"],item["id"]) for item in collected}), len(collected))

    def test_relation_and_archive_path_safety(self):
        event = self.center.detail("event_stream",1)
        self.assertEqual(event["relations"],[{"category":"raw_logs","id":"7","relation":"verified_raw_event"}])
        self.assertEqual(self.center.detail("raw_logs",7)["relations"][0]["id"],"1")
        self.assertEqual(self.center.detail("auto_facts",1)["relations"][0]["id"],"1")
        self.assertEqual(self.center.detail("reflection","b1")["relations"][0]["id"],"7")
        archive = self.center.detail("archives","a1")
        self.assertEqual(archive["relations"][0]["id"],"7")
        self.assertNotIn("/private",json.dumps(archive))
        self.assertEqual(self.center.detail("archives","a3")["provenance_status"],"unavailable")
        work = self.center.detail("reflection_work","r1")
        self.assertEqual({r["category"] for r in work["relations"]},{"event_stream","raw_logs"})
        self.assertNotIn("LEASE SECRET",json.dumps(work))
        self.assertEqual(self.center.detail("l0",1)["relations"],[])

    def test_stale_and_duplicate_relation_fail_closed(self):
        with self.conn() as c:
            c.execute("UPDATE event_stream SET content='different' WHERE id=1")
        self.assertEqual(self.center.detail("event_stream",1)["relations"],[])
        self.assertEqual(self.center.detail("raw_logs",7)["relations"],[])
        self.assertEqual(self.center.records(kind="auto_facts")["total"],0)
        with self.conn() as c:
            c.execute("UPDATE event_stream SET content='hello literal %_ own-value' WHERE id=1")
            c.execute("INSERT INTO reflection_raw_event_links SELECT * FROM reflection_raw_event_links")
        self.assertEqual(self.center.detail("event_stream",1)["relations"],[])

    def test_no_inferred_relation_for_same_text_time_or_wrong_owner(self):
        with self.conn() as c:
            c.execute("DELETE FROM reflection_raw_event_links")
        self.assertEqual(self.center.detail("event_stream",1)["relations"],[])
        for kind, ident in [("event_stream",2),("raw_logs",8),("l0",2),("l1",2),("l2",2),
                            ("tasks",2),("reflection","b2"),("archives","a2"),("auto_facts",2),
                            ("auto_facts",3),("auto_facts",4),("auto_facts",5),("relationship",OWNER)]:
            with self.subTest(kind=kind,ident=ident), self.assertRaises(LookupError):
                self.center.detail(kind,ident)

    def test_legacy_input_order_and_archive_chronology_differ(self):
        with self.conn() as c:
            c.execute("INSERT INTO raw_logs VALUES(10,?,'assistant','earlier timestamp later id',?,NULL,0)", (OWNER, TIME - 100))
            rows = [dict(r) for r in c.execute("SELECT * FROM raw_logs WHERE id IN (7,10) ORDER BY id")]
            legacy = digest([[r["id"],r["role"],r["content"]] for r in rows])
            archive = digest(sorted(rows,key=lambda r:(r["created_at"],r["id"])))
            c.execute("UPDATE reflection_batches SET raw_ids='7,10',content_hash=? WHERE batch_id='b1'", (legacy,))
            c.execute("UPDATE archive_batches SET source_ids='7,10',payload_sha256=? WHERE archive_id='a1'", (archive,))
        for kind,ident in [("reflection","b1"),("archives","a1")]:
            with self.subTest(kind=kind):
                self.assertEqual({r["id"] for r in self.center.detail(kind,ident)["relations"]},{"7","10"})

    def test_authority_manifest_membership_and_occupancy_agree(self):
        with self.conn() as c:
            c.execute("UPDATE reflection_work SET raw_ids='[999]' WHERE owner COLLATE BINARY=?", (OWNER,))
        self.assertEqual(self.center.detail("reflection_work","r1")["relations"],[])
        with self.conn() as c:
            c.execute("UPDATE reflection_work SET raw_ids='[7]' WHERE owner COLLATE BINARY=?", (OWNER,))
            c.execute("UPDATE reflection_source_items SET state='hold'")
        self.assertEqual(self.center.detail("reflection_work","r1")["relations"],[])
        with self.conn() as c:
            c.execute("UPDATE reflection_source_items SET state='reviewed'")
            c.execute("UPDATE reflection_work SET event_ids='[99]' WHERE owner COLLATE BINARY=?", (OWNER,))
        self.assertEqual(self.center.detail("reflection_work","r1")["relations"],[])

    def test_invalid_parameters(self):
        for args in [{"page":0},{"limit":101},{"page":True},{"limit":1.5},{"q":None},{"q":"q"*501},
                     {"kind":"event_stream; SELECT"},{"source":[]},{"start":"not-a-date"},
                     {"start":"2026-03-01","end":"2026-01-01"}]:
            with self.subTest(args=args),self.assertRaises(ValueError):
                self.center.records(**args)
        for id in ["",None,True,"x"*201]:
            with self.subTest(id=id),self.assertRaises(ValueError):
                self.center.detail("event_stream",id)

    def test_preview_and_detail_limit(self):
        with self.conn() as c:
            c.execute("UPDATE event_stream SET content=? WHERE id=1", ("x" * (MAX_DETAIL + 100) + "needle",))
        result = self.center.records(q="needle",kind="event_stream")["items"][0]
        self.assertIn("needle",result["preview"])
        self.assertLessEqual(len(result["preview"]),PREVIEW)
        self.assertTrue(result["truncated"])
        detail = self.center.detail("event_stream",1)
        self.assertEqual(len(detail["content"]),MAX_DETAIL)
        self.assertTrue(detail["truncated"])

    def test_blob_owner_denied_even_matching_utf8(self):
        with self.conn() as c:
            c.execute("INSERT INTO event_stream(id,user_id,role,content,kind,source,created_at) VALUES(3,?,'assistant','BLOB SECRET','chat','import',?)",
                      (OWNER.encode(), TIME))
        self.assertEqual(self.center.records(kind="event_stream")["total"],1)

    def test_wal_snapshot_read_no_business_write(self):
        writer = self.conn()
        self.addCleanup(writer.close)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE event_stream SET content='UNCOMMITTED SECRET' WHERE id=1")
        result = self.center.detail("event_stream",1)
        self.assertIn("hello",result["content"])
        self.assertNotIn("UNCOMMITTED",result["content"])
        writer.rollback()


if __name__ == "__main__":
    unittest.main()
