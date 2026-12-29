"""Matrix management HTTP tests. Use B03 components on PYTHONPATH."""

import http.client
import importlib
import json
import secrets
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ("tests", "backend", "docs")]
components = ROOT.parents[1] / "components"
if (components / "agent_dispatch" / "management.py").is_file():
    sys.path.insert(0, str(components))
server = importlib.import_module("test_chat")
demo = importlib.import_module("make_memory_demo")
agg = importlib.import_module("aggregator")
try:
    management = importlib.import_module("agent_dispatch.management")
except ModuleNotFoundError as exc:
    if exc.name not in ("agent_dispatch", "agent_dispatch.management"):
        raise
    management = None

PATH = "/matrix/api/dispatch/desk"


class Disabled(unittest.TestCase):
    def test_no_write_by_default(self):
        token = secrets.token_hex(24)
        instance = server.make_server(
            host="127.0.0.1", port=0, token=token, static_dir=ROOT / "frontend", aggregator=object()
        )
        with server.serving(instance) as port:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
            self.addCleanup(c.close)
            c.request(
                "POST",
                PATH,
                b"{}",
                {
                    "Cookie": "matrix_session=" + instance.create_session(),
                    "X-Matrix-Desk": "1",
                    "Content-Type": "application/json",
                    "Origin": f"http://127.0.0.1:{port}",
                },
            )
            response = c.getresponse()
            self.assertEqual(response.status, 403)
            self.assertEqual(json.loads(response.read())["error"], "desk_disabled")

    def test_startup_guards(self):
        for host, secure in (("127.0.0.1", False), ("0.0.0.0", True), ("localhost", True)):
            with self.assertRaises(ValueError):
                server.make_server(
                    host=host,
                    port=0,
                    token="test",
                    static_dir=ROOT / "frontend",
                    aggregator=object(),
                    secure_cookie=secure,
                    dispatch_control_dir="invalid",
                )


@unittest.skipUnless(management, "needs agent_dispatch.management on PYTHONPATH")
class Orders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        demo.build(root / "demo", dispatch=True)
        self.cfg = root / "demo" / "demo.json"
        self.config = json.loads(self.cfg.read_text())
        self.config["matrix_order_management"] = True
        self.cfg.write_text(json.dumps(self.config))
        self.a = agg.MatrixAggregator(root / "demo" / "data", self.cfg)
        self.db = root / "desk" / "agent_dispatch.db"
        self.svc = management.AgentDispatchService(self.db)
        self.adapters = []
        for name in ("private-agent-a", "private-agent-b"):
            self.svc.register_executor(
                "demo",
                {
                    "executor_id": name,
                    "adapter_kind": "pull",
                    "authorized_projects": ["sample"],
                    "capabilities": ["text_review", "python_syntax"],
                    "online_state": "online",
                    "remaining_percent": 100,
                },
            )
            adapter = importlib.import_module("agent_dispatch.pull").PullAdapter(
                self.svc, "demo", name, "sample"
            )
            self.svc.register_adapter(name, adapter)
            self.adapters.append(adapter)
        self.token = secrets.token_hex(32)
        self.revoke = root / "sentinel"
        self.instance = server.make_server(
            host="127.0.0.1",
            port=0,
            static_dir=ROOT / "frontend",
            token=self.token,
            aggregator=self.a,
            secure_cookie=True,
            dispatch_control_dir=self.db.parent,
            revoke_file=self.revoke,
        )
        self.port = self.enterContext(server.serving(self.instance))
        self.cookie = "matrix_session=" + self.instance.create_session()
        self.desk = self.instance.order_desk.api

    def post(self, op, *, status=200, headers=None, path=PATH, method="POST", raw=None, **kwargs):
        h = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
            "Cookie": self.cookie,
            "X-Matrix-Desk": "1",
            **(headers or {}),
        }
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(c.close)
        c.request(method, path, raw or json.dumps({"op": op, **kwargs}).encode(), h)
        r = c.getresponse()
        body = r.read()
        self.assertEqual((r.status, r.getheader("Cache-Control")), (status, "no-store"), body)
        self.assertNotIn(self.token.encode(), body)
        self.assertNotIn(b"private-agent-", body)
        return json.loads(body)

    def listing(self):
        return self.post("list", offset=0)

    def create(self):
        packet = dict(
            executor=self.listing()["agents"][0]["handle"],
            profile="text_review",
            title="private-title",
            description="<script>not code</script>",
            key="1" * 32,
        )
        self.post("create", **packet)
        return packet

    def detail(self):
        return self.post("detail", order=self.listing()["orders"][0]["order"])

    def test_create_and_replay(self):
        packet = self.create()
        self.assertTrue(self.post("create", **packet)["replayed"])
        self.post("create", status=409, **{**packet, "title": "changed"})
        self.assertEqual(len(self.listing()["orders"]), 1)
        snapshot = self.a.dispatch_activity()
        self.assertTrue(snapshot["management"])
        self.assertEqual(snapshot["counts"]["queue"], 1)
        self.assertNotIn("private-title", str(snapshot))
        self.assertEqual(self.detail()["tag"], snapshot["groups"]["queue"][0]["tag"])

    def test_edit_dispatch_review(self):
        self.create()
        old = self.detail()["ticket"]
        self.post("pause", ticket=old)
        self.post("resume", ticket=old, status=409)
        self.post(
            "assign", ticket=self.detail()["ticket"], executor=self.listing()["agents"][1]["handle"]
        )
        self.post("append", ticket=self.detail()["ticket"], text="also check punctuation")
        self.post("resume", ticket=self.detail()["ticket"])
        for op in ("rework", "approve"):
            out = self.svc.dispatch_once("demo")["outcomes"][0]
            self.assertTrue(out["dispatched"])
            adapter = self.adapters[1]
            job = adapter.claim()
            self.assertTrue(job["claimed"])
            if op == "approve":
                self.assertIn("fix title", job["task"]["additional_requirements"])
            adapter.worker(
                "finish",
                job["job_id"],
                job["token"],
                {"status": "succeeded", "summary": "<b>inert</b>"},
            )
            self.svc.poll_once("demo")
            item = self.detail()
            self.assertEqual(item["summary"], "<b>inert</b>")
            self.assertNotIn(job["token"], str(item))
            self.post(
                op, ticket=item["ticket"], **({"text": "fix title"} if op == "rework" else {})
            )
            self.post("approve", ticket=item["ticket"], status=409)
        self.assertEqual(self.detail()["state"], "completed")

    def test_cancel_claimed(self):
        self.create()
        self.svc.dispatch_once("demo")
        a = self.adapters[0]
        job = a.claim()
        self.post("cancel", ticket=self.detail()["ticket"])
        self.assertEqual(self.detail()["state"], "cancelling")
        a.worker("stopped", job["job_id"], job["token"])
        self.svc.poll_once("demo")
        self.assertEqual(self.detail()["state"], "cancelled")

    def test_origin_and_cookie(self):
        self.post("ping", headers={"Authorization": "Bearer " + self.token}, status=401)
        self.post("ping", headers={"Cookie": "invalid"}, status=401)
        self.post("ping", headers={"Origin": "https://other.invalid"}, status=403)
        self.post("ping", headers={"Origin": "null"}, status=403)
        self.post("ping", headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"})
        self.post("ping", headers={"X-Matrix-Desk": "0"}, status=400)
        self.post("ping", path=PATH + "?other", status=400)
        self.post("ping", method="GET", status=405)

    def test_bad_fields(self):
        for op in (
            "dispatch",
            "force",
            "retry",
            "confirm-cancel",
            "run",
            "record-result",
            "set-owner",
        ):
            self.post(op, status=400)
        self.post("ping", subject="other", status=400)
        self.post("list", offset=True, status=400)
        self.post("list", offset=0, project="other", status=400)
        self.post("ping", raw=b'{"op":"ping","op":"ping"}', status=400)
        self.post("ping", raw=b"x" * 33000, status=400)
        self.assertEqual(self.listing()["orders"], [])

    def test_ticket_binding(self):
        self.create()
        prior = self.detail()
        self.post("detail", order=prior["ticket"], status=409)
        self.post("cancel", ticket=prior["tag"], status=409)
        self.cookie = "matrix_session=" + self.instance.create_session()
        self.post("cancel", ticket=prior["ticket"], status=409)
        self.assertEqual(self.detail()["state"], "queued")

    def test_configuration_revoked(self):
        self.create()
        t = self.detail()["ticket"]
        self.cfg.write_text(json.dumps({**self.config, "matrix_order_management": False}))
        self.post("cancel", ticket=t, status=403)
        self.cfg.write_text(json.dumps(self.config))
        self.post("ping", status=403)
        self.assertEqual(self.desk.listing()["orders"][0]["status"], "queued")

    def test_emergency_revoked_before_commit(self):
        self.create()
        ticket = self.detail()["ticket"]
        real = self.desk.apply

        def revoke(*args, authorized, **kwargs):
            count = 0

            def check():
                nonlocal count
                count += 1
                if count == 3:
                    self.revoke.touch()
                return authorized()

            return real(*args, authorized=check, **kwargs)

        self.desk.apply = revoke
        self.post("cancel", ticket=ticket, status=403)
        self.assertEqual(self.desk.listing()["orders"][0]["status"], "queued")
        self.revoke.unlink()
        self.post("ping", status=401)

    def test_changed_store(self):
        self.db.rename(self.db.with_suffix(".old"))
        self.post("ping", status=403)
        self.assertFalse(self.db.exists())
