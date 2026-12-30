"""Run explicitly with B01 on PYTHONPATH. All data is temporary and synthetic."""

import importlib
import json
import sys
import tempfile
from pathlib import Path

from agent_dispatch.pull import PullAdapter
from agent_dispatch.service import AgentDispatchService
from agent_dispatch.worker import run

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
Aggregator = importlib.import_module("aggregator").MatrixAggregator


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfg = root / "demo.json"
        cfg.write_text(
            json.dumps(
                {
                    "owner_user_id": "owner",
                    "matrix_dispatch_demo": True,
                    "matrix_dispatch": {
                        "owner_user_id": "owner",
                        "subject_id": "demo",
                        "project_id": "sample",
                    },
                }
            )
        )
        view = Aggregator(root, cfg)
        svc = AgentDispatchService(str(root / "agent_dispatch.db"))
        adapter = PullAdapter(svc, "demo", "worker", "sample")
        svc.register_adapter("worker", adapter)
        svc.register_executor(
            "demo",
            {
                "executor_id": "worker",
                "adapter_kind": "pull",
                "authorized_projects": ["sample"],
                "capabilities": ["python_syntax"],
                "online_state": "online",
                "remaining_percent": 100,
            },
        )
        svc.submit_plan(
            "demo",
            {
                "project_id": "sample",
                "goal": "verify",
                "tasks": [
                    {
                        "key": "check",
                        "title": "private-sentinel",
                        "description": "raise SystemExit(1)",
                        "required_capabilities": ["python_syntax"],
                        "acceptance_rules": ["summary_present", "tests_passed", "manual_review"],
                    }
                ],
            },
        )

        def one(group):
            snap = view.dispatch_activity()
            assert "private-sentinel" not in json.dumps(snap)
            assert sum(snap["counts"].values()) == snap["counts"][group] == 1
            return snap["groups"][group][0]

        tag = one("queue")["tag"]
        out = svc.dispatch_once("demo")["outcomes"][0]
        assert one("active")["delivery"] == "queued"
        assert run(adapter, "syntax", out["attempt_id"])["state"] == "succeeded"
        assert one("active")["delivery"] == "succeeded"
        svc.poll_once("demo")
        assert one("review")["received"]
        svc.review_result("demo", out["task_id"], decision="pass", reviewer="demo")
        assert one("closed")["tag"] == tag
        assert one("closed")["state"] == "completed"
        print("PASS B01 -> Matrix: queued, offered, delivered, review, completed")


if __name__ == "__main__":
    main()
