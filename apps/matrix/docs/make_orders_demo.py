"""Create a new isolated B03 example. No existing directory is accepted."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from agent_dispatch.management import ProjectDesk
from agent_dispatch.pull import PullAdapter
from agent_dispatch.service import AgentDispatchService
from make_memory_demo import OWNER, build


def create(root):
    build(root)
    config = root / "demo.json"
    settings = json.loads(config.read_text())
    settings.update(
        matrix_order_management=True,
        matrix_dispatch_demo=True,
        matrix_dispatch={"owner_user_id": OWNER, "subject_id": "demo", "project_id": "sample"},
    )
    config.write_text(json.dumps(settings), encoding="utf-8")
    path = root / "work-orders" / "agent_dispatch.db"
    svc = AgentDispatchService(path)
    adapters = {}
    for name in ("demo-first", "demo-second"):
        svc.register_executor(
            "demo",
            {
                "executor_id": name,
                "adapter_kind": "pull",
                "authorized_projects": ["sample"],
                "capabilities": ["python_syntax", "text_review"],
                "online_state": "online",
                "remaining_percent": 100,
            },
        )
        adapters[name] = PullAdapter(svc, "demo", name, "sample")
        svc.register_adapter(name, adapters[name])
    desk = ProjectDesk(path, "demo", "sample")
    for i in range(2):
        desk.apply(
            "create",
            authorized=lambda: True,
            title=f"样例评审 {i + 1}",
            key=f"{i:032x}",
            description="检查一份合成的项目交接说明。",
            profile="text_review",
            executor="demo-first",
        )
        svc.dispatch_once("demo")
        a = adapters["demo-first"]
        job = a.claim()
        a.worker(
            "finish",
            job["job_id"],
            job["token"],
            {"status": "succeeded", "summary": "建议补充验收步骤。<b>纯文本</b>"},
        )
        svc.poll_once("demo")


if __name__ == "__main__":
    create(Path(sys.argv[1]))
