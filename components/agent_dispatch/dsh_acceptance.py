"""Operator-only B04 gateway check. No DB, command, identity or prompt arguments."""

from __future__ import annotations

import argparse
import json
import secrets
import tempfile
from pathlib import Path

from . import dsh_bridge
from .management import ProjectDesk
from .pull import PullAdapter
from .service import AgentDispatchService


def check(*, submit=False):
    if not dsh_bridge._installed():
        return {"state": "gateway_unavailable"}
    if not submit:
        try:
            return {"state": dsh_bridge._exchange(None, lambda: False)}
        except dsh_bridge._ERRORS:
            return {"state": "probe_failed"}

    with tempfile.TemporaryDirectory(prefix="b04-synthetic-", dir="/tmp") as folder:
        path = Path(folder) / "synthetic.db"
        subject, project, executor = "fixture", "sample", "dsh-sample"
        service = AgentDispatchService(path)
        service.register_executor(
            subject,
            {
                "executor_id": executor,
                "platform": "dsh",
                "adapter_kind": "pull",
                "authorized_projects": [project],
                "capabilities": ["text_review"],
                "online_state": "online",
                "remaining_percent": 100,
            },
        )
        service.register_adapter(executor, PullAdapter(service, subject, executor, project))
        desk = ProjectDesk(path, subject, project)
        challenge = "B04-" + secrets.token_hex(8)
        task = desk.apply(
            "create",
            authorized=lambda: True,
            executor=executor,
            profile="text_review",
            title="合成文本回收验收",
            description="请仅返回以下一行文本，不加引号或说明。\n" + challenge,
            key=secrets.token_hex(16),
        )["task"]
        offer = service.dispatch_once(subject)["outcomes"][0]
        if not offer["dispatched"]:
            return {"state": "no_offer"}
        result = dsh_bridge.run(path, subject, project, executor, offer["attempt_id"])
        if result["state"] != "succeeded":
            return result
        service.poll_once(subject)
        detail = desk.inspect(task)
        if detail["state"] != "awaiting_review":
            return {"state": "review_not_reached"}
        if detail["summary"].strip() != challenge:
            return {"state": "challenge_mismatch"}
        return {"state": "awaiting_review", "challenge_matched": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--submit-one-synthetic",
        action="store_true",
        help="authorize one synthetic external text review through the installed gateway",
    )
    args = parser.parse_args()
    try:
        result = check(submit=args.submit_one_synthetic)
    except dsh_bridge._ERRORS:
        result = {"state": "unconfirmed"}
    print(json.dumps(result))
    return 0 if result["state"] in ("ready", "awaiting_review") else 2


if __name__ == "__main__":
    raise SystemExit(main())
