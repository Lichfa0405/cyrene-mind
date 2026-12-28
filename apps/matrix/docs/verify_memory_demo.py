"""Run a bounded real-HTTP smoke of the synthetic fixture, no model or real DB."""
from __future__ import annotations

import hashlib
import json
import os
import select
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from make_memory_demo import build


def verify():
    here = Path(__file__).resolve().parent
    server = here.parent / "backend" / "server.py"
    with tempfile.TemporaryDirectory(prefix="matrix02c-") as tmp:
        root = Path(tmp) / "demo"
        build(root)
        db = root / "data" / "cyrene_memory.db"
        before = hashlib.sha256(db.read_bytes()).hexdigest()
        env = {**os.environ, "MATRIX_COOKIE_SECURE": "1", "MATRIX_MEMORY_BODY_ENABLED": "1",
               "MATRIX_ACCESS_TOKEN": "fixture-only-123456789",
               "MATRIX_REVOKE_FILE": str(root / "token.revoke")}
        env.pop("MATRIX_PILOT_OWNER_NAMESPACE", None)
        env.pop("MATRIX_ALLOWED_HOSTS", None)
        env.pop("MATRIX_DEPLOY_COMMIT_FILE", None)
        proc = subprocess.Popen(
            [sys.executable, str(server), "--host", "127.0.0.1", "--port", "0",
             "--db-dir", str(root / "data"), "--prod-config", str(root / "demo.json"),
             "--token-file", str(root / "token")], env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
        )
        count = 0

        def check(condition, label):
            nonlocal count
            if not condition:
                raise RuntimeError("synthetic smoke failed: " + label)
            count += 1

        # No dependency on proxy environment or a system-wide real backend.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            if not select.select([proc.stdout], [], [], 8)[0]:
                raise RuntimeError("synthetic server startup timeout")
            line = proc.stdout.readline().strip()
            if not line.startswith("Matrix listening on http://127.0.0.1:"):
                raise RuntimeError("synthetic server failed to start")
            endpoint = line.split()[-1].rstrip("/") + "/matrix/api/memory-center"

            def http(path, payload=None, authenticated=True):
                headers = {"Authorization": "Bearer " + env["MATRIX_ACCESS_TOKEN"]} if authenticated else {}
                if payload is not None:
                    headers["Content-Type"] = "application/json"
                data = None if payload is None else json.dumps(payload).encode()
                request = urllib.request.Request(endpoint + path, data=data, headers=headers)
                try:
                    response = opener.open(request, timeout=4)
                except urllib.error.HTTPError as err:
                    response = err
                with response:
                    if response.headers.get("Cache-Control") != "no-store":
                        raise RuntimeError("synthetic smoke failed: cache header")
                    return response.status, json.load(response)

            check(http("/capabilities", authenticated=False)[0] == 401, "missing auth")
            status, cap = http("/capabilities")
            check(status == 200 and cap["enabled"], "enabled capability")
            status, result = http("/search", {"kind": "event_stream", "limit": 20})
            check(status == 200 and result["total"] == 72 and len(result["items"]) == 20, "bounded pagination")
            check(http("/search", {"q": "FOREIGN_SENTINEL"})[1]["total"] == 0, "foreign search")
            check(http("/detail", {"kind": "event_stream", "id": "999"})[0] == 404, "foreign detail")
            detail = http("/detail", {"kind": "event_stream", "id": "1"})[1]["item"]
            check(detail["relations"] and detail["relations"][0]["id"] == "101", "verified relation")
            detail = http("/detail", {"kind": "archives", "id": "demo-archive"})[1]["item"]
            check(not detail["relations"], "missing archived material")
            check(http("/search", {"subject": "demo-other"})[0] == 400, "subject override")
            check(http("/capabilities?do_not_log_me=private")[0] == 400, "URL query refusal")
            (root / "token.revoke").write_text("revoke", encoding="utf-8")
            check(http("/search", {"q": "英语"})[0] == 403, "emergency revoke")
            check(hashlib.sha256(db.read_bytes()).hexdigest() == before, "read-only source")
        finally:
            proc.terminate()
            _, stderr = proc.communicate(timeout=8)
            check("do_not_log_me" not in stderr and "FOREIGN_SENTINEL" not in stderr
                  and env["MATRIX_ACCESS_TOKEN"] not in stderr, "access log privacy")
        print(f"{count} synthetic HTTP checks passed, no cache, DB bytes unchanged; local HTTP only, TLS not verified.")


if __name__ == "__main__":
    verify()
