"""Cursor RPC contract on synthetic SQLite and actual loopback HTTP."""
import contextlib
import hashlib
import http.client
import io
import json
import sqlite3
import threading
import unittest

import test_memory_http as fixture
from server import MEMORY_CAPABILITIES, MEMORY_SEARCH
from test_memory_http import BODY_SECRET, TOKEN


class CursorHTTPTest(unittest.TestCase):
    tearDown = fixture.MemoryHTTPTest.tearDown
    start = fixture.MemoryHTTPTest.start
    request = fixture.MemoryHTTPTest.request

    def setUp(self):
        fixture.MemoryHTTPTest.setUp(self)
        with sqlite3.connect(self.db) as con:
            con.executemany("INSERT INTO event_stream VALUES(?,?,?,?,?,?,?)", [
                (4, "owner1", "user", BODY_SECRET + "-second", "message", "synthetic", 1700000000),
                (5, "owner1", "assistant", BODY_SECRET + "-third", "message", "synthetic", 1690000000),
            ])
        self.filters = {"pagination": "cursor", "q": BODY_SECRET, "kind": "event_stream", "limit": 1}

    def search(self, server, cursor=None, *, filters=None, **kwargs):
        body = {**self.filters, **(filters or {}), "cursor": cursor}
        return self.request(server, MEMORY_SEARCH, body=body, **kwargs)

    def invalid(self, server, cursor, *, filters=None, **kwargs):
        status, body, headers = self.search(server, cursor, filters=filters, **kwargs)
        self.assertEqual(status, 400)
        self.assertEqual(body, {"ok": False, "error": "invalid_cursor"})
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_task_status_before_pagination_and_cursor_scope(self):
        with sqlite3.connect(self.db) as con:
            con.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,"
                        "title TEXT,summary TEXT,status TEXT COLLATE NOCASE,created_at REAL,updated_at REAL)")
            con.executemany("INSERT INTO tasks VALUES(?,?,'demo','body',?,?,?)",
                            [(n, "Owner1" if n==6 else "owner1", state, n, n)
                             for n,state in enumerate(["active","paused","active","done","ACTIVE",None,"active"],1)])
        server = self.start()
        filters = {"kind":"tasks", "task_status":"active", "q":"demo"}
        code, page, _ = self.search(server, filters=filters)
        self.assertEqual((code,page["total"],page["items"][0]["id"]), (200,3,"7"))
        cursor=page["next_cursor"]
        self.invalid(server,cursor,filters={**filters,"task_status":"done"})
        self.invalid(server,cursor,filters={"kind":"tasks","q":"demo"})
        self.assertEqual(self.search(server,cursor,filters=filters)[1]["items"][0]["id"],"3")
        for state in ("other","paused","done"):
            result=self.search(server,filters={**filters,"task_status":state})[1]
            self.assertEqual(result["total"],1)
        self.assertEqual(self.search(server,filters={"task_status":"active"})[0],400)
        self.assertEqual(self.search(server,filters={**filters,"task_status":"private"})[0],400)

    def test_cursor_opaque_first_continuation_and_reuse(self):
        server = self.start()
        before = hashlib.sha256(self.db.read_bytes()).digest()
        self.assertTrue(self.request(server, MEMORY_CAPABILITIES, method="GET")[1]["cursor_pagination"])
        code, first, _ = self.search(server)
        self.assertEqual(code, 200)
        self.assertEqual(first["total"], 3)
        self.assertEqual(first["items"][0]["id"], "4")
        self.assertTrue(first["has_more"])
        self.assertNotIn("page", first)
        self.assertNotIn("next_anchor", first)
        t1 = first["next_cursor"]
        self.assertNotIn(BODY_SECRET, t1)
        self.assertNotIn("owner1", t1)
        self.assertNotIn("event_stream", t1)
        code, second, _ = self.search(server, t1)
        self.assertEqual(code, 200)
        self.assertIsNone(second["total"])
        self.assertEqual(second["items"][0]["id"], "1")
        self.assertEqual(second["sources"], [])
        self.assertTrue(all(c["count"] is None for c in second["categories"]))
        code, third, _ = self.search(server, second["next_cursor"])
        self.assertEqual(code, 200)
        self.assertEqual(third["items"][0]["id"], "5")
        self.assertFalse(third["has_more"])
        self.assertIsNone(third["next_cursor"])
        code, again, _ = self.search(server, t1)
        self.assertEqual(code, 200)
        self.assertEqual(again["items"], second["items"])
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).digest(), before)
        code, offset, _ = self.request(server, MEMORY_SEARCH, body={"pagination": "offset", "page": 2, "limit": 1})
        self.assertEqual(code, 200)
        self.assertEqual(offset["page"], 2)
        self.assertNotIn("next_cursor", offset)

    def test_cursor_tamper_filters_expiry_and_restart(self):
        server = self.start()
        clock = [100.0]
        server.cursor_clock = lambda: clock[0]
        token = self.search(server)[1]["next_cursor"]
        for bad in ("", False, [], {}, "x" * 98, token[:-1] + ("a" if token[-1] != "a" else "b")):
            self.invalid(server, bad)
        for changes in ({"q": "other"}, {"kind": "all"}, {"source": "synthetic"},
                        {"start": "2023-01-01"}, {"end": "2024-01-01"}, {"limit": 2}):
            self.invalid(server, token, filters=changes)
        # Canonical omitted default keys and explicitly supplied defaults agree.
        self.assertEqual(self.search(server, token, filters={"start": None, "end": None, "source": None})[0], 200)
        clock[0] += server.cursor_ttl
        self.invalid(server, token)
        restarted = self.start()
        self.invalid(restarted, token)
        for body in ({"pagination": "cursor", "page": 1}, {"cursor": token},
                     {"pagination": "other"}, {"pagination": "cursor", "anchor": {}},
                     {"pagination": "cursor", "cursor_mode": True}):
            self.assertEqual(self.request(server, MEMORY_SEARCH, body=body)[0], 400)

    def test_cursor_bounded_registry_no_access_log_text(self):
        server = self.start()
        server.cursor_capacity = 2
        logs = io.StringIO()
        with contextlib.redirect_stderr(logs):
            old = self.search(server)[1]["next_cursor"]
            mid = self.search(server)[1]["next_cursor"]
            latest = self.search(server)[1]["next_cursor"]
            self.assertEqual(len(server.cursor_entries), 2)
            self.invalid(server, old)
            self.assertEqual(self.search(server, mid)[0], 200)
            self.assertEqual(len(server.cursor_entries), 2)
        self.assertNotIn(BODY_SECRET, logs.getvalue())
        for token in (old, mid, latest):
            self.assertNotIn(token, logs.getvalue())
        self.assertNotIn(BODY_SECRET, repr(server.cursor_entries))
        self.assertNotIn(TOKEN, repr(server.cursor_entries))

    def login_cookie(self, server):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=3)
        try:
            conn.request("POST", "/matrix/auth/login", "token=" + TOKEN,
                         {"Content-Type": "application/x-www-form-urlencoded"})
            with conn.getresponse() as response:
                self.assertEqual(response.status, 303)
                response.read()
                return response.getheader("Set-Cookie").split(";", 1)[0]
        finally:
            conn.close()

    def test_cursor_bound_to_session_bearer_and_generation(self):
        server = self.start()
        one = self.login_cookie(server)
        two = self.login_cookie(server)
        t1 = self.search(server, token=None, headers={"Cookie": one})[1]["next_cursor"]
        self.invalid(server, t1, token=None, headers={"Cookie": two})
        self.invalid(server, t1)  # same owner but Bearer is a different auth principal
        self.assertEqual(self.search(server, t1, token=None, headers={"Cookie": one})[0], 200)
        bearer = self.search(server)[1]["next_cursor"]
        self.invalid(server, bearer, token=None, headers={"Cookie": one})
        # Revocation observed then removed cannot restore an earlier cursor.
        self.revoke_path.touch()
        self.assertEqual(self.search(server, bearer)[0], 403)
        self.revoke_path.unlink()
        self.invalid(server, bearer)
        self.assertEqual(self.search(server, t1, token=None, headers={"Cookie": one})[0], 401)
        fresh = self.search(server)[1]["next_cursor"]
        rotated = "second-synthetic-token-2234"
        self.token_path.write_text(rotated)
        self.assertEqual(self.search(server, fresh)[0], 401)
        self.invalid(server, fresh, token=rotated)
        self.token_path.write_text(TOKEN)
        self.invalid(server, fresh)

    def test_cursor_inflight_revocation_discards_page(self):
        server = self.start()
        token = self.search(server)[1]["next_cursor"]
        entered = threading.Event()
        release = threading.Event()
        original = server.memory_center.records
        response = []
        def delayed(**kwargs):
            result = original(**kwargs)
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test timeout")
            return result
        server.memory_center.records = delayed
        worker = threading.Thread(target=lambda: response.append(self.search(server, token)))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.revoke_path.touch()
            self.assertEqual(self.request(server, MEMORY_CAPABILITIES, method="GET")[0], 403)
            self.revoke_path.unlink()
            self.invalid(server, token)  # observed generation transition invalidates old tokens
        finally:
            release.set()
            worker.join(4)
        self.assertEqual(len(response), 1)
        self.assertEqual(response[0][0], 403)
        self.assertNotIn(BODY_SECRET, json.dumps(response[0][1]))


if __name__ == "__main__":
    unittest.main()
