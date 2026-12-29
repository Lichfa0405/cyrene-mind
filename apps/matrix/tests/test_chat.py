"""No external services. All messages and credentials below are test fixtures."""
import contextlib
import http.client
import importlib
import json
import secrets
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
make_server = importlib.import_module("server").make_server
PREFIX = importlib.import_module("chat").PREFIX


@contextlib.contextmanager
def serving(server):
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class ChatTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.owner = base / "owner.json"
        self.owner.write_text('{"owner_user_id":"demo"}')
        self.key = secrets.token_urlsafe(32)
        self.token = secrets.token_urlsafe(32)
        self.binding = base / "binding.json"
        self.calls = []
        self.ready = threading.Event()
        self.resume = threading.Event()
        self.resume.set()
        fixture = self

        class Host(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fixture.calls.append((self.path, self.headers["Authorization"], msg))
                fixture.ready.set()
                fixture.resume.wait(3)
                if msg["text"] == "fail":
                    self.send_error(503, "do-not-forward")
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"reply": "<b>demo</b>", "ignored": "private"}).encode())

            def do_GET(self):
                fixture.calls.append((self.path, self.headers["Authorization"], None))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"history":[{"role":"user","content":"hello","hidden":"secret"}]}')

        port = self.enterContext(serving(ThreadingHTTPServer(("127.0.0.1", 0), Host)))
        self.binding.write_text(json.dumps({"owner_user_id":"demo", "token":self.key, "port":port}))
        self.binding.chmod(0o600)
        self.args = dict(host="127.0.0.1", port=0, static_dir=ROOT/"frontend",
                         aggregator=SimpleNamespace(owner="demo", prod_config=self.owner),
                         token=self.token, secure_cookie=True, chat_config=self.binding)
        self.server = make_server(**self.args)
        self.port = self.enterContext(serving(self.server))

    def api(self, op, body=None, *, headers=None, port=None):
        c = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=5)
        try:
            request_headers = {"Authorization": "Bearer " + self.token, "Content-Type":"application/json"}
            request_headers.update(headers or {})
            c.request("GET" if body is None else "POST", PREFIX+op,
                      None if body is None else json.dumps(body).encode(), request_headers)
            r = c.getresponse()
            self.assertEqual(r.getheader("Cache-Control"), "no-store")
            return r.status, json.loads(r.read())
        finally:
            c.close()

    def message(self):
        room = self.api("rooms", {})[1]["rooms"][0]
        return {"room":room, "request_id": secrets.token_hex(16), "text":"你好"}

    def test_off_by_default_and_transport(self):
        with serving(make_server(**{**self.args, "chat_config":None})) as port:
            self.assertFalse(self.api("status", port=port)[1]["enabled"])
            self.assertEqual(self.api("rooms", {}, port=port)[0], 403)
        for values in ({"host":"0.0.0.0"}, {"secure_cookie":False}):
            with self.assertRaises(ValueError):
                make_server(**{**self.args, **values})

    def test_upstream_contract_and_dedup(self):
        msg = self.message()
        self.assertEqual(self.api("send", msg), (200, {"ok":True, "reply":"<b>demo</b>"}))
        self.assertEqual(self.api("send", msg)[0], 409)
        self.assertEqual(len(self.calls), 1)
        path, auth, sent = self.calls[0]
        self.assertEqual((path,auth), ("/api/chat", "Bearer " + self.key))
        self.assertEqual(set(sent), {"session","text"})
        self.assertNotEqual(sent["session"], msg["room"])
        self.assertEqual(sent["text"], "你好")
        result = self.api("history", {"room":msg["room"]})[1]
        self.assertEqual(result["history"], [{"role":"user","content":"hello"}])
        self.assertEqual(self.calls[-1][0], "/api/history?session=" + sent["session"])
        self.assertEqual(len(self.api("new", {})[1]["rooms"]), 2)

    def test_cookie_isolation(self):
        def browser():
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            c.request("POST","/matrix/auth/login","token="+self.token,
                      {"Content-Type":"application/x-www-form-urlencoded"})
            r = c.getresponse()
            cookie = r.getheader("Set-Cookie").split(";")[0]
            r.read()
            c.close()
            return {"Cookie":cookie, "Authorization":""}
        a, b = browser(), browser()
        room = self.api("rooms", {}, headers=a)[1]["rooms"][0]
        self.assertEqual(self.api("history", {"room":room}, headers=b)[0], 404)
        self.assertEqual(self.api("history", {"room":room}, headers=a)[0], 200)

    def test_scope_and_message(self):
        self.assertEqual(self.api("status", headers={"Authorization":""})[0], 401)
        self.assertEqual(self.api("rooms", {}, headers={"Origin":"https://example.invalid"})[0], 403)
        msg = self.message()
        for patch in ({"owner":"different"}, {"session":"unused"}, {"text":"  /help"},
                      {"text":" "}, {"text":"x"*8193}, {"text":None}):
            self.assertEqual(self.api("send", {**msg, **patch})[0], 400)
        self.assertFalse(self.calls)

    def test_owner_or_binding_change(self):
        self.owner.write_text('{"owner_user_id":"new"}')
        self.assertEqual(self.api("status")[0],403)
        self.owner.write_text('{"owner_user_id":"demo"}')
        self.assertEqual(self.api("status")[0],403)
        self.assertFalse(self.calls)

    def test_binding_removed(self):
        self.binding.unlink()
        self.assertEqual(self.api("status")[0],403)
        self.assertFalse(self.calls)

    def test_busy_and_late_reply(self):
        self.resume.clear()
        msg = self.message()
        with ThreadPoolExecutor(1) as pool:
            late = pool.submit(self.api, "send", msg)
            self.assertTrue(self.ready.wait(2))
            self.assertEqual(self.api("send", {**msg,"request_id":secrets.token_hex(16)})[0],409)
            self.server.revoke_all_sessions()
            self.resume.set()
            self.assertEqual(late.result()[0],403)
        self.assertEqual(len(self.calls),1)

    def test_redacted_error(self):
        self.assertEqual(self.api("send",{**self.message(),"text":"fail"}),
                         (502, {"ok":False, "error":"memory_rejected"}))
        self.assertEqual(len(self.calls),1)
