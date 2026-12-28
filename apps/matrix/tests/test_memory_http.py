"""Independent HTTP boundary tests: only a synthetic database and loopback."""
import contextlib
import hashlib
import http.client
import io
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from aggregator import MatrixAggregator  # noqa: E402
from server import (  # noqa: E402
    MEMORY_CAPABILITIES,
    MEMORY_DETAIL,
    MEMORY_SEARCH,
    make_server,
)

TOKEN = "synthetic-token-not-real-01"
BODY_SECRET = "test-body-only-never-in-logs"
FOREIGN_SECRET = "foreign-record-must-not-deliver"


class MemoryHTTPTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "cyrene_memory.db"
        with sqlite3.connect(self.db) as con:
            con.execute("CREATE TABLE event_stream(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,role TEXT,content TEXT,kind TEXT,source TEXT,created_at REAL)")
            con.executemany("INSERT INTO event_stream VALUES(?,?,?,?,?,?,?)", [
                (1, "owner1", "user", BODY_SECRET, "message", "synthetic", 1700000000),
                (2, "Owner1", "assistant", FOREIGN_SECRET, "message", "foreign-source", 1700000001),
                (3, "other", "assistant", FOREIGN_SECRET, "message", "foreign-source", 1700000002),
            ])
        self.cfg = self.root / "config.json"
        self.cfg.write_text(json.dumps({"owner_user_id": "owner1"}))
        self.token_path = self.root / "token"
        self.token_path.write_text(TOKEN)
        self.revoke_path = self.root / "revoke"
        self.agg = MatrixAggregator(self.root, self.cfg)
        self.static = Path(__file__).resolve().parents[1] / "frontend"
        self.servers = []

    def tearDown(self):
        for server, worker in reversed(self.servers):
            server.shutdown()
            server.server_close()
            worker.join(3)
        self.temp.cleanup()

    def start(self, *, enabled=True, secure=True, host="127.0.0.1"):
        server = make_server(host=host, port=0, static_dir=self.static, aggregator=self.agg,
                             token=TOKEN, secure_cookie=secure,
                             memory_body_enabled=enabled, token_file=self.token_path,
                             revoke_file=self.revoke_path)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.servers.append((server, worker))
        return server

    def request(self, server, path, *, method="POST", body=None, raw=None, token=TOKEN, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        req_headers = {"Content-Type": "application/json"}
        if token is not None:
            req_headers["Authorization"] = "Bearer " + token
        req_headers.update(headers or {})
        if raw is None and method == "POST":
            raw = json.dumps({} if body is None else body)
        try:
            connection.request(method, path, raw, req_headers)
            response = connection.getresponse()
            text = response.read().decode()
            return response.status, json.loads(text) if text else None, dict(response.getheaders())
        finally:
            connection.close()

    def test_opt_in_secure_loopback_only_and_no_default_adapter(self):
        server = self.start(enabled=False, secure=False)
        self.assertIsNone(server.memory_center)
        code, caps, headers = self.request(server, MEMORY_CAPABILITIES, method="GET")
        self.assertEqual(code, 200)
        self.assertEqual(caps, {"ok": True, "enabled": False, "kinds": [], "categories": [], "sources": []})
        self.assertEqual(headers["Cache-Control"], "no-store")
        for path in (MEMORY_SEARCH, MEMORY_DETAIL):
            code, content, _ = self.request(server, path)
            self.assertEqual(code, 403)
            self.assertEqual(content["error"], "memory_body_disabled")
        for secure, host in ((False, "127.0.0.1"), (True, "0.0.0.0"), (True, "localhost")):
            with self.subTest(secure=secure, host=host), self.assertRaises(ValueError):
                self.start(secure=secure, host=host)

    def test_allow_exact_owner_and_never_write(self):
        server = self.start()
        before = hashlib.sha256(self.db.read_bytes()).digest()
        code, caps, _ = self.request(server, MEMORY_CAPABILITIES, method="GET")
        self.assertEqual(code, 200)
        self.assertTrue(caps["enabled"])
        self.assertNotIn("foreign-source", caps["sources"])
        code, results, headers = self.request(server, MEMORY_SEARCH, body={"q": BODY_SECRET})
        self.assertEqual(code, 200)
        self.assertEqual(results["total"], 1)
        self.assertEqual(results["items"][0]["content"], BODY_SECRET)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        for key in ("owner", "subject", "user_id", "owner_user_id", "db_dir", "sql", "path"):
            code, result, _ = self.request(server, MEMORY_SEARCH, body={key: "other"})
            self.assertEqual(code, 400)
            self.assertNotIn(FOREIGN_SECRET, json.dumps(result))
        code, res, _ = self.request(server, MEMORY_DETAIL, body={"kind": "event_stream", "id": "1"})
        self.assertEqual(code, 200)
        self.assertEqual(res["item"]["content"], BODY_SECRET)
        for ident in ("2", "3", "999"):
            code, result, _ = self.request(server, MEMORY_DETAIL, body={"kind": "event_stream", "id": ident})
            self.assertEqual(code, 404)
            self.assertEqual(result, {"ok": False, "error": "not_found"})
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).digest(), before)

    def test_auth_host_origin_and_no_forwarded_override(self):
        server = self.start()
        for token in (None, "not-the-valid-token"):
            self.assertEqual(self.request(server, MEMORY_SEARCH, token=token)[0], 401)
        self.assertEqual(self.request(server, MEMORY_SEARCH, headers={"Host": "evil.test"})[0], 403)
        for headers in (
            {"Origin": "https://evil.test", "X-Forwarded-Proto": "https"},
            {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
            {"Origin": "http://127.0.0.1:1234"}, {"Origin": "null"},
        ):
            self.assertEqual(self.request(server, MEMORY_SEARCH, headers=headers)[0], 403)
        port = server.server_address[1]
        self.assertEqual(self.request(server, MEMORY_SEARCH, headers={
            "Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin",
        })[0], 200)
        self.assertEqual(self.request(server, MEMORY_SEARCH, headers={
            "Origin": "null", "Sec-Fetch-Site": "same-origin",
        })[0], 200)
        self.assertEqual(self.request(server, MEMORY_SEARCH + "?q=" + BODY_SECRET)[0], 400)
        for method in ("GET", "PUT", "PATCH", "DELETE"):
            self.assertEqual(self.request(server, MEMORY_SEARCH, method=method)[0], 405)
        self.assertEqual(self.request(server, "/matrix/api/memory-center/export")[0], 405)

    def test_invalid_payload_and_log_redaction(self):
        server = self.start()
        logs = io.StringIO()
        with contextlib.redirect_stderr(logs):
            for raw in ("null", "[]", '{"q":"one","q":"two"}', '{"q":NaN}',
                        '{"page":true}', '{"q":{}}', '{"q":"' + "x" * 9000 + '"}',
                        '{"q":"' + BODY_SECRET):
                code, result, _ = self.request(server, MEMORY_SEARCH, raw=raw)
                self.assertEqual(code, 400, raw[:50])
                self.assertNotIn(BODY_SECRET, json.dumps(result))
            code, _, _ = self.request(server, MEMORY_SEARCH, raw='{}', headers={"Content-Type": "text/plain"})
            self.assertEqual(code, 400)
            self.assertEqual(self.request(server, MEMORY_SEARCH, body={"q": BODY_SECRET})[0], 200)
            self.assertEqual(self.request(server, MEMORY_SEARCH + "?q=" + BODY_SECRET)[0], 400)
            self.assertEqual(self.request(server, "/matrix/api/memory-center/" + BODY_SECRET)[0], 405)
            self.assertEqual(self.request(server, MEMORY_SEARCH, headers={"Origin": "https://" + BODY_SECRET})[0], 403)
            self.assertEqual(self.request(server, MEMORY_SEARCH, headers={"Host": BODY_SECRET})[0], 403)
        self.assertNotIn(BODY_SECRET, logs.getvalue())
        self.assertNotIn(TOKEN, logs.getvalue())
        self.assertIn("POST " + MEMORY_SEARCH, logs.getvalue())

    def test_owner_authority_change_requires_restart(self):
        server = self.start()
        self.assertEqual(self.request(server, MEMORY_SEARCH)[0], 200)
        self.cfg.write_text('{"owner_user_id":"other"}')
        self.assertEqual(self.request(server, MEMORY_SEARCH)[0], 403)
        self.cfg.write_text('{"owner_user_id":"owner1"}')
        self.assertEqual(self.request(server, MEMORY_SEARCH)[0], 403)
        fresh = self.start()
        self.assertEqual(self.request(fresh, MEMORY_SEARCH)[0], 200)
        self.cfg.unlink()
        self.assertEqual(self.request(fresh, MEMORY_SEARCH)[0], 403)

    def test_inflight_revocation_cannot_deliver_body(self):
        for action in ("rotate", "sentinel", "owner", "owner_restore", "logout_all", "logout_cookie"):
            with self.subTest(action=action):
                self.token_path.write_text(TOKEN)
                self.cfg.write_text('{"owner_user_id":"owner1"}')
                self.revoke_path.unlink(missing_ok=True)
                server = self.start()
                entered = threading.Event()
                release = threading.Event()
                orig = server.memory_center.records
                def delayed(orig=orig, entered=entered, release=release, **kwargs):
                    result = orig(**kwargs)
                    entered.set()
                    if not release.wait(4):
                        raise RuntimeError("test timeout")
                    return result
                server.memory_center.records = delayed
                response = []
                request_kwargs = {"body": {"q": BODY_SECRET}}
                sid = None
                if action == "logout_cookie":
                    sid = server.create_session()
                    request_kwargs.update(token=None, headers={"Cookie": "matrix_session=" + sid})
                worker = threading.Thread(
                    target=lambda response=response, server=server, request_kwargs=request_kwargs: response.append(
                        self.request(server, MEMORY_SEARCH, **request_kwargs)
                    )
                )
                worker.start()
                try:
                    self.assertTrue(entered.wait(3))
                    if action == "rotate":
                        self.token_path.write_text("rotated-token-synthetic-02")
                    elif action == "sentinel":
                        self.revoke_path.touch()
                    elif action in ("owner", "owner_restore"):
                        self.cfg.write_text('{"owner_user_id":"other"}')
                        if action == "owner_restore":
                            self.assertEqual(self.request(server, MEMORY_CAPABILITIES, method="GET")[0], 403)
                            self.cfg.write_text('{"owner_user_id":"owner1"}')
                            self.assertEqual(self.request(server, MEMORY_CAPABILITIES, method="GET")[0], 403)
                    elif action == "logout_all":
                        # Use production HTTP path, no direct mutation.
                        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=3)
                        conn.request("POST", "/matrix/auth/logout-all", "", {"Authorization": "Bearer " + TOKEN})
                        with conn.getresponse() as r:
                            self.assertEqual(r.status, 303)
                            r.read()
                        conn.close()
                    else:
                        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=3)
                        conn.request("POST", "/matrix/auth/logout", "", {"Cookie": "matrix_session=" + sid})
                        with conn.getresponse() as r:
                            self.assertEqual(r.status, 303)
                            r.read()
                        conn.close()
                finally:
                    release.set()
                    worker.join(5)
                self.assertEqual(len(response), 1)
                self.assertIn(response[0][0], (401, 403))
                self.assertNotIn(BODY_SECRET, json.dumps(response[0][1]))

    def test_token_observation_serialized_with_rotation(self):
        server = self.start()
        entered = threading.Event()
        release = threading.Event()
        original = Path.read_text
        first = True
        reads = threading.Lock()
        results = []
        rotated = "second-synthetic-token-1234"

        def delayed_read(path, *args, **kwargs):
            nonlocal first
            raw = original(path, *args, **kwargs)
            if path == self.token_path:
                with reads:
                    block = first
                    first = False
                if block:
                    entered.set()
                    if not release.wait(4):
                        raise RuntimeError("test timeout")
            return raw

        with patch.object(Path, "read_text", delayed_read):
            old = threading.Thread(target=lambda: results.append(("old", self.request(server, MEMORY_SEARCH))))
            new = threading.Thread(target=lambda: results.append(("new", self.request(server, MEMORY_SEARCH, token=rotated))))
            old.start()
            try:
                self.assertTrue(entered.wait(3))
                # While an observed token read is paused, a second refresh
                # cannot enter its auth transition. The pre-fix read occurred
                # outside the lock, so this deterministic assertion failed.
                acquired = server.session_lock.acquire(blocking=False)
                if acquired:
                    server.session_lock.release()
                self.assertFalse(acquired)
                self.token_path.write_text(rotated)
                new.start()
            finally:
                release.set()
                old.join(5)
                if new.ident is not None:
                    new.join(5)
        self.assertEqual(len(results), 2)
        by_name = dict(results)
        self.assertIn(by_name["old"][0], (401, 403))
        self.assertEqual(by_name["new"][0], 200)
        self.assertEqual(self.request(server, MEMORY_SEARCH)[0], 401)
        self.assertEqual(self.request(server, MEMORY_SEARCH, token=rotated)[0], 200)

    def test_missing_database_503_no_path_disclosure_or_creation(self):
        server = self.start()
        self.db.unlink()
        code, result, _ = self.request(server, MEMORY_SEARCH)
        self.assertEqual(code, 503)
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
