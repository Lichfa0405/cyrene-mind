"""Run as a module after staging the pinned runtime and model adapter. No sockets."""
import asyncio
import io
import json
import multiprocessing
import socket
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import replace
from http.client import HTTPResponse
from pathlib import Path
from unittest.mock import patch

from ..memory_port.host import build_reader
from ..model_port import bind, client, load
from ..runtime.__main__ import worker_slot
from ..runtime.reader import Reader
from ..runtime.synthetic import OWNER, initialize
from ..thinker.wake_evidence import fingerprint

KEY = "fixture-only-never-archive"


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


class Wire:
    """Two synthetic responses through the actual model client's JSON/HTTP parser."""

    def __init__(self):
        self.sock = self
        self.calls = 0

    def connect(self):
        pass

    def settimeout(self, seconds):
        require(seconds > 0, "timeout")

    def close(self):
        pass

    def request(self, method, path, body, headers):
        self.calls += 1
        messages = json.loads(body)["messages"]
        rows = json.loads(messages[-1]["content"])["evidence"]
        require("canary" not in str(messages) and KEY not in str(messages), "data leak")
        require(headers["Authorization"] == "Bearer " + KEY, "auth")
        if self.calls == 1:
            require(len(rows) == 5 and "amber" not in str(rows), "first read")
            require(any(r["ref"] == "l2:1" and r["raw_link_available"] for r in rows), "link")
            self.answer = {"action": "query", "query": {"from_ref": "l2:1"}}
        else:
            require(self.calls == 2 and len(rows) == 6 and "amber" in str(rows), "followback")
            self.answer = {"action": "final", "conclusion": "amber", "reason": "original choice",
                           "unknown": "deployment", "refs": ["event:1"]}

    def makefile(self, mode):
        data = json.dumps({"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps(self.answer), "reasoning_content": "hidden-canary"}}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 5, "total_tokens": 35}}).encode()
        return io.BytesIO(f"HTTP/1.1 200 OK\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)

    def getresponse(self):
        response = HTTPResponse(self)
        response.begin()
        return response


def app_for(root):
    profile = replace(load(Path(client.__file__).with_name("example.json")), enabled=True)
    config, models = bind(profile, {profile.key_env: KEY}, allow_network=True)
    config.update(enabled=True, scheduler={"enabled": True}, scopes={"demo": {
        "since": 0, "until": 100, "sources": ["event", "l2"],
        "projects": {"included": ["l2:1", *[f"event:{i}" for i in range(1, 7)]],
                     "other": ["event:7"]},
        "links": {"l2:1": ["event:1", "event:7"]}}})
    return build_reader(root, OWNER, config, models, database=root / "selected.db")


def submit(app):
    payload = app.prepare_job({"request_id": "fixed", "scope_id": "demo",
                               "question": "Original choice?", "filters": {"project": "included"}})
    require(fingerprint(app, payload), "empty wake evidence")
    return app.scheduler.store.submit("fixed", payload, payload["fingerprint"], payload["timeout"])


async def worker(root):
    wire = Wire()
    with worker_slot(root) as acquired, patch.object(client, "HTTPSConnection", return_value=wire):
        require(acquired, "lock")
        app = app_for(root)
        try:
            app.start()
            async with asyncio.timeout(10):
                while True:
                    job = Reader(root).list()[0]
                    if job["status"] not in ("queued", "running"):
                        break
                    await asyncio.sleep(0.08)
            require(job["status"] == "completed" and wire.calls == 2, str(job))
        finally:
            await app.close()


def child(root):
    with patch.object(socket.socket, "connect", side_effect=RuntimeError("network disabled")):
        asyncio.run(worker(root))


def run():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "state"
        initialize(root)
        db = root / "selected.db"
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript("""
                CREATE TABLE event_stream(id INTEGER,user_id TEXT,role TEXT,content TEXT,created_at REAL);
                CREATE TABLE l2_events(id INTEGER,user_id TEXT,event_time REAL,created_at REAL,content TEXT);
            """)
            conn.execute("INSERT INTO l2_events VALUES(1,?,50,50,'verify original')", (OWNER,))
            for i in range(1, 8):
                text = "amber" if i == 1 else "filler" if i < 6 else "excluded-canary"
                conn.execute("INSERT INTO event_stream VALUES(?,?,'user',?,?)",
                             (i, OWNER if i != 6 else "foreign", text, i))
            conn.commit()
        originals = {p: p.read_bytes() for p in (db, root / "cyrene_memory.db")}
        app = app_for(root)
        first = submit(app)
        require(first["status"] == "queued", "submit")
        proc = multiprocessing.get_context("spawn").Process(target=child, args=(root,))
        proc.start()
        proc.join(20)
        if proc.is_alive():
            proc.kill()
            proc.join()
            raise TimeoutError("worker stalled")
        require(proc.exitcode == 0, "worker exit")
        job = Reader(root).detail(first["job_id"])
        require(submit(app)["job_id"] == job["job_id"], "dedup")
        require(len(Reader(root).list()) == 1 and job["attempt_no"] == 1, "attempt")
        result = job["result"]
        require(job["model_calls"] == 2, "call count")
        require(job["usage"]["total_tokens"] == 70, "aggregate usage")
        require(result["conclusion"] == "amber" and result["additional_rounds"] == 1, "answer")
        require([s["ref"] for s in result["sources"]] == ["event:1"], "citation")
        require(all(p.read_bytes() == data for p, data in originals.items()), "source changed")
        archive = (root / "thinker.db").read_bytes()
        for word in ("canary", KEY, str(db)):
            require(word.encode() not in archive and word not in str(job), "archive leak")
        print(json.dumps({"completed": 1, "attempts": 1, "requests": 2, "citation": "event:1",
                          "readonly": True, "synthetic": True}))


if __name__ == "__main__":
    with patch.object(socket.socket, "connect", side_effect=RuntimeError("network disabled")):
        run()
