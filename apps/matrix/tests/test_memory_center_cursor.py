"""Cursor paging regressions. All records are synthetic, on a temporary SQLite DB."""
import math
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from memory_center import DataSourceUnavailable, MemoryCenter


class CursorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "cyrene_memory.db"
        with sqlite3.connect(self.path) as c:
            c.executescript("""
                CREATE TABLE event_stream(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,
                 role TEXT, content TEXT, kind TEXT, source TEXT, created_at REAL);
                CREATE TABLE l1_working(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,
                 key TEXT,value TEXT,updated_at REAL);
                CREATE TABLE reflection_work(owner TEXT,request_id TEXT PRIMARY KEY,mode TEXT,state TEXT);
                INSERT INTO event_stream VALUES
                    (1,'owner','user','find literal %_ event','chat','live',30),
                    (2,'owner','assistant','find event','chat','live',30),
                    (9,'owner','user','find event','chat','live',20),
                    (10,'owner','assistant','find event','chat','live',20),
                    (99,'OWNER','user','FOREIGN CONTROL','chat','live',100),
                    (100,'owner','user','find untimed','chat','import',NULL),
                    (101,'owner','user','find untimed','chat','import',NULL);
                INSERT INTO l1_working VALUES
                    (1,'owner','find','l1 tie',30),(2,'owner','find','l1 old',10),
                    (3,'OWNER','find','FOREIGN CONTROL',40);
                INSERT INTO reflection_work VALUES
                    ('owner','same-a','legacy','reserved'),
                    ('owner','same-z','legacy','reserved');
            """)
        self.center = MemoryCenter(self.path.parent, "owner")

    def collect_cursor(self, *, limit=2, **filters):
        items, anchor, first, pages = [], None, None, 0
        while True:
            result = self.center.records(cursor_mode=True, anchor=anchor, limit=limit, **filters)
            pages += 1
            self.assertLess(pages, 15)
            if first is None:
                first = result
                self.assertEqual(first["page"], 1)
            else:
                self.assertIsNone(result["total"])
                self.assertTrue(all(cat["count"] is None for cat in result["categories"]))
                self.assertEqual(result["sources"], [])
            items += result["items"]
            anchor = result["next_anchor"]
            if not result["has_more"]:
                self.assertIsNone(anchor)
                return first, items
            self.assertIsNotNone(anchor)
            self.assertEqual(len(result["items"]), limit)

    def test_cursor_matches_offset_across_equal_times_and_nulls(self):
        offset = self.center.records(limit=100)
        first, items = self.collect_cursor(limit=1)
        self.assertEqual(first["total"], 10)
        self.assertEqual(items, offset["items"])
        self.assertEqual(first["categories"], offset["categories"])
        self.assertEqual(first["sources"], offset["sources"])
        self.assertEqual(len({(row["category"],row["id"]) for row in items}), 10)

    def test_filtered_cursor_matches_literal_source_and_dates(self):
        for filters in ({"q":"find", "kind":"event_stream"},
                        {"q":"%_", "kind":"event_stream"},
                        {"source":"import"},
                        {"start":"1970-01-01","end":"1970-01-01"}):
            with self.subTest(filters=filters):
                first, rows = self.collect_cursor(limit=2, **filters)
                expected = self.center.records(limit=100, **filters)
                self.assertEqual(first["total"], expected["total"])
                self.assertEqual(rows, expected["items"])

    def test_cursor_uses_no_offset_or_repeat_count(self):
        statements = []
        original = self.center._read
        @contextmanager
        def traced():
            with original() as conn:
                conn.set_trace_callback(statements.append)
                yield conn
        self.center._read = traced
        first = self.center.records(cursor_mode=True, limit=1)
        self.assertTrue(any("COUNT(*)" in s.upper() for s in statements))
        self.assertFalse(any(" OFFSET " in s.upper() for s in statements))
        statements.clear()
        second = self.center.records(cursor_mode=True, anchor=first["next_anchor"], limit=1)
        self.assertIsNone(second["total"])
        self.assertFalse(any("COUNT(*)" in s.upper() or " OFFSET " in s.upper() for s in statements))
        self.assertEqual(len(second["items"]), 1)

    def test_insert_ahead_of_boundary_does_not_repeat_or_shift(self):
        first = self.center.records(cursor_mode=True, kind="event_stream", limit=2)
        ids = [row["id"] for row in first["items"]]
        with sqlite3.connect(self.path) as c:
            c.execute("INSERT INTO event_stream VALUES(1000,'owner','user','new','chat','live',40)")
            c.execute("INSERT INTO event_stream VALUES(1001,'owner','user','older','chat','live',15)")
        anchor = first["next_anchor"]
        while anchor:
            page = self.center.records(cursor_mode=True, anchor=anchor, kind="event_stream", limit=2)
            ids.extend(row["id"] for row in page["items"])
            anchor = page["next_anchor"]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn("1000", ids)
        self.assertIn("1001", ids)
        self.assertEqual(set(ids), {"1","2","9","10","100","101","1001"})

    def test_empty_last_page_and_deletion(self):
        empty = self.center.records(cursor_mode=True, q="impossible")
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["items"], [])
        self.assertFalse(empty["has_more"])
        self.assertIsNone(empty["next_anchor"])
        first = self.center.records(cursor_mode=True, kind="event_stream", limit=2)
        with sqlite3.connect(self.path) as c:
            c.execute("DELETE FROM event_stream WHERE user_id COLLATE BINARY='owner'")
        second = self.center.records(cursor_mode=True, kind="event_stream", anchor=first["next_anchor"])
        self.assertEqual(second["items"], [])
        self.assertFalse(second["has_more"])
        self.assertIsNone(second["next_anchor"])

    def test_invalid_anchors(self):
        bad = [{}, [], {"time":30,"category":"event_stream","id":"1","extra":1},
               {"time":"30","category":"event_stream","id":"1"},
               {"time":True,"category":"event_stream","id":"1"},
               {"time":float("nan"),"category":"event_stream","id":"1"},
               {"time":float("inf"),"category":"event_stream","id":"1"},
               {"time":2**64,"category":"event_stream","id":"1"},
               {"time":None,"category":"evil","id":"1"},
               {"time":None,"category":"event_stream","id":1},
               {"time":None,"category":"event_stream","id":""},
               {"time":None,"category":"event_stream","id":"a\x00b"},
               {"time":None,"category":"event_stream","id":"x"*201}]
        for anchor in bad:
            with self.subTest(anchor=anchor), self.assertRaises(ValueError):
                self.center.records(cursor_mode=True, anchor=anchor)
        for kwargs in ({"cursor_mode":True,"page":2}, {"cursor_mode":1},
                       {"anchor":{"time":30,"category":"event_stream","id":"1"}},
                       {"cursor_mode":True,"kind":"l1","anchor":{"time":30,"category":"event_stream","id":"1"}}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.center.records(**kwargs)

    def test_inf_is_unknown_timestamp_and_can_be_paged(self):
        with sqlite3.connect(self.path) as c:
            c.execute("INSERT INTO event_stream VALUES(102,'owner','user','infinite','chat','live',?)", (math.inf,))
        _, items = self.collect_cursor(kind="event_stream",limit=1)
        self.assertEqual(items,self.center.records(kind="event_stream",limit=100)["items"])
        self.assertEqual(len(items),7)
        row = next(r for r in items if r["id"]=="102")
        self.assertIsNone(row["created_at"])

    def test_duplicate_sort_tuple_fails_closed_at_boundary(self):
        with sqlite3.connect(self.path) as c:
            c.execute("DROP TABLE reflection_work")
            c.execute("CREATE TABLE reflection_work(owner TEXT,request_id TEXT,mode TEXT,state TEXT)")
            c.executemany("INSERT INTO reflection_work VALUES ('owner',?,'legacy','reserved')",
                          [("duplicate",),("duplicate",),("a",)])
        with self.assertRaises(DataSourceUnavailable):
            self.center.records(cursor_mode=True,kind="reflection_work",limit=1)

    def test_signed_and_fractional_sort_times(self):
        with sqlite3.connect(self.path) as c:
            c.executemany("INSERT INTO event_stream VALUES(?,'owner','user','fractional','chat','live',?)",
                          [(200, -10.000000001),(201, -10.0),(202, -10.000000002),
                           (203, 30.000000001),(204, 30.000000002)])
        first, items = self.collect_cursor(kind="event_stream",limit=2)
        expected = self.center.records(kind="event_stream",limit=100)["items"]
        self.assertEqual(items,expected)
        self.assertEqual(first["next_anchor"]["time"],30.000000001)

    def test_cursor_reads_do_not_write(self):
        before = self.path.read_bytes()
        self.collect_cursor()
        self.assertEqual(before,self.path.read_bytes())


if __name__ == "__main__":
    unittest.main()
