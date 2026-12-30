"""JSON command line interface for the standalone dispatch component.

Run from the repository root:
    PYTHONPATH=components python3 -m agent_dispatch summary
    PYTHONPATH=components python3 -m agent_dispatch --db ./dispatch.db init

Every successful command prints one JSON document to stdout and exits 0.
Validation, authorization, state and adapter errors print a JSON error document
to stderr and exit 2. Nothing here connects to a real executor or production
service; adapters are opt-in through ``--adapters`` or the built-in demo.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from agent_dispatch.adapters import ManualHandoffAdapter, SyntheticAdapter
    from agent_dispatch.errors import DispatchError
    from agent_dispatch.http_stub import LoopbackHttpAdapter
    from agent_dispatch.pull import PullAdapter
    from agent_dispatch.script_adapter import FixedScriptAdapter
    from agent_dispatch.service import CONTRACT_VERSION, AgentDispatchService
else:
    from .adapters import ManualHandoffAdapter, SyntheticAdapter
    from .errors import DispatchError
    from .http_stub import LoopbackHttpAdapter
    from .pull import PullAdapter
    from .script_adapter import FixedScriptAdapter
    from .service import CONTRACT_VERSION, AgentDispatchService


class CliError(Exception):
    """A bad command line value that should exit with code 2."""


def _json_error(exc: BaseException) -> dict[str, Any]:
    message = str(exc)
    if isinstance(exc, KeyError) and len(exc.args) == 1 and isinstance(exc.args[0], str):
        message = exc.args[0]
    error: dict[str, Any] = {"type": type(exc).__name__, "message": message}
    reason = getattr(exc, "reason", None)
    if isinstance(reason, str) and reason:
        error["reason"] = reason
    return {"ok": False, "error": error}


def _load_json_text(text: str, field: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CliError(f"{field}: invalid JSON ({exc.msg})") from exc


def _load_json_arg(spec: str | None, path: str | None, field: str, *, required: bool = True) -> Any:
    if spec is not None and path is not None:
        raise CliError(f"use either --{field} or --{field}-file, not both")
    if spec is not None:
        return _load_json_text(spec, field)
    if path is not None:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError(f"{field}-file: cannot read file ({exc.strerror or 'read error'})") from exc
        return _load_json_text(text, field)
    if required:
        raise CliError(f"--{field} or --{field}-file is required")
    return None


def _build_adapters(svc: AgentDispatchService, config_path: str | None, subject: str) -> None:
    """Register local adapters from a JSON file mapping executor_id -> spec.

    Supported kinds: pull, synthetic, loopback_http, fixed_script, manual_handoff.
    The file is opt-in; without it dispatch reports ``adapter_unavailable``.
    """
    if config_path is None:
        return
    try:
        data = json.loads(Path(config_path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise CliError(f"--adapters: cannot read file ({exc.strerror or 'read error'})") from exc
    except json.JSONDecodeError as exc:
        raise CliError(f"--adapters: invalid JSON ({exc.msg})") from exc
    if not isinstance(data, dict):
        raise CliError("--adapters: expected a JSON object keyed by executor_id")
    for executor_id, spec in data.items():
        if not isinstance(spec, dict):
            raise CliError(f"--adapters[{executor_id}]: expected an object")
        kind = spec.get("kind", "synthetic")
        try:
            if kind == "pull":
                if set(spec) != {"kind", "project", "subject"} or spec["subject"] != subject:
                    raise CliError("pull requires exact subject and project")
                adapter = PullAdapter(svc, subject, executor_id, spec["project"])
            elif kind == "synthetic":
                adapter: Any = SyntheticAdapter(
                    executor_id, profile=spec.get("profile"), behaviours=spec.get("behaviours"),
                )
            elif kind == "loopback_http":
                adapter = LoopbackHttpAdapter(
                    executor_id, spec["url"], timeout=float(spec.get("timeout", 2.0)),
                )
            elif kind == "fixed_script":
                adapter = FixedScriptAdapter(
                    executor_id, spec["job_root"], script=spec.get("script", "ok"),
                    profile=spec.get("profile"),
                )
            elif kind == "manual_handoff":
                adapter = ManualHandoffAdapter(
                    executor_id, spec["root"], profile=spec.get("profile"),
                )
            else:
                raise CliError(f"--adapters[{executor_id}]: unknown kind '{kind}'")
        except KeyError as exc:
            raise CliError(f"--adapters[{executor_id}]: missing field {exc.args[0]}") from exc
        svc.register_adapter(executor_id, adapter)


def _add_common(parser: argparse.ArgumentParser, *, sub: bool = False) -> None:
    if sub:
        parser.add_argument("--db", default=argparse.SUPPRESS, help="SQLite database path")
        parser.add_argument("--subject", default=argparse.SUPPRESS, help="subject id")
        parser.add_argument("--project", default=argparse.SUPPRESS, help="optional project filter")
        parser.add_argument("--actor", default=argparse.SUPPRESS, help="audit actor label")
    else:
        parser.add_argument(
            "--db", default=os.environ.get("AGENT_DISPATCH_DB", "agent_dispatch.db"),
            help="SQLite database path (default: AGENT_DISPATCH_DB or ./agent_dispatch.db)",
        )
        parser.add_argument("--subject", default="local", help="subject id (default: local)")
        parser.add_argument("--project", default=None, help="optional project filter")
        parser.add_argument("--actor", default="cli", help="audit actor label (default: cli)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent_dispatch",
        description="Agent dispatch - no real executors by default. Opt-in local pull bridge.",
    )
    _add_common(parser)
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        child = sub.add_parser(name, help=help_text)
        _add_common(child, sub=True)
        return child

    add("init", "initialise the SQLite store (idempotent)")
    add("demo", "run the built-in synthetic end-to-end demo in one process").add_argument(
        "--keep", action="store_true", help="keep the demo database when using a temporary file",
    )

    p = add("register-executor", "register or update an executor")
    p.add_argument("--spec", default=None, help="executor spec as a JSON object")
    p.add_argument("--spec-file", default=None, help="path to a JSON file with the executor spec")

    p = add("register-pool", "register or update a shared quota pool")
    p.add_argument("--spec", default=None, help="pool spec as a JSON object")
    p.add_argument("--spec-file", default=None, help="path to a JSON file with the pool spec")

    p = add("report-quota", "report remaining quota for an executor or shared pool")
    p.add_argument("--executor", default=None, help="executor id (mutually exclusive with --pool)")
    p.add_argument("--pool", default=None, help="shared pool id (mutually exclusive with --executor)")
    p.add_argument("--remaining", type=float, required=True, help="remaining percent (0-100)")
    p.add_argument("--reset-at", default=None, help="reset time (ISO-8601 or unix seconds)")
    p.add_argument("--reserve", type=float, default=None, help="reserve percent")
    p.add_argument("--slot", type=float, default=None, help="slot percent for a shared pool")
    p.add_argument("--source", default="manual", help="quota report source label")

    p = add("submit-plan", "validate and submit a task plan (idempotent)")
    p.add_argument("--plan", default=None, help="plan as a JSON object")
    p.add_argument("--plan-file", default=None, help="path to a JSON file with the plan")
    p.add_argument("--key", default=None, help="idempotency key")
    p.add_argument("--source", default="user", choices=("user", "demiurge"), help="plan source")

    for name, help_text in (("dispatch", "dispatch ready tasks"), ("poll", "poll active attempts")):
        p = add(name, help_text)
        p.add_argument("--worker", default="cli", help="worker id")
        p.add_argument("--limit", type=int, default=None, help="maximum tasks/attempts this call")
        p.add_argument("--adapters", default=None, help="opt-in JSON adapter configuration file")

    p = add("pull", "trusted local worker bridge, private JSON via stdin/stdout")
    p.add_argument("--executor", required=True)
    p.add_argument("operation", choices=("claim", "check", "stopped", "finish"))

    add("status", "compact operational status (stable contract subset)")
    add("summary", "full Matrix-facing summary snapshot")

    p = add("task", "show one task with attempts, evidence and optional audit")
    p.add_argument("--task-id", required=True)
    p.add_argument("--audit", action="store_true", help="include audit events for the task")

    p = add("cancel", "cancel a task (waits for external confirmation when needed)")
    p.add_argument("--adapters")
    p.add_argument("--task-id", required=True)

    p = add("confirm-cancel", "confirm that an external job stopped after a cancel request")
    p.add_argument("--task-id", required=True)

    for name, help_text in (("pause", "pause an undispatched task"), ("resume", "resume a paused task")):
        p = add(name, help_text)
        p.add_argument("--task-id", required=True)

    p = add("add-requirement", "append a requirement and bump the task/subtree version")
    p.add_argument("--task-id", required=True)
    p.add_argument("--requirement", required=True)

    p = add("set-priority", "change task priority")
    p.add_argument("--task-id", required=True)
    p.add_argument("--priority", type=int, required=True)

    p = add("assign", "pin or unpin an executor for an undispatched task")
    p.add_argument("--task-id", required=True)
    p.add_argument("--executor", default=None, help="executor id; omit to unpin")

    p = add("review", "record a manual review decision for an awaiting task")
    p.add_argument("--task-id", required=True)
    p.add_argument("--decision", required=True, choices=("pass", "rework"))
    p.add_argument("--reviewer", required=True)
    p.add_argument("--notes", default="")

    p = add("verify-unknown", "check an UNKNOWN attempt without re-dispatching")
    p.add_argument("--adapters")
    p.add_argument("--task-id", required=True)

    p = add("retry-unknown", "human-confirmed re-dispatch of an UNKNOWN attempt as a new attempt")
    p.add_argument("--task-id", required=True)
    p.add_argument("--confirm", action="store_true", help="explicit confirmation")
    p.add_argument("--ack-risk", action="store_true", help="acknowledge duplicate-execution risk")
    p.add_argument("--reason", required=True, help="saved basis for the decision")
    p.add_argument("--expected-attempt-no", type=int, default=None, help="optimistic concurrency guard")

    add("export-contract", "print the stable Matrix query contract (fields only, no data)")
    return parser


def _status_view(svc: AgentDispatchService, subject: str, project: str | None) -> dict[str, Any]:
    full = svc.summary(subject, project_id=project)
    keys = (
        "contract_version", "generated_at", "subject_id", "project_id", "counts", "current",
        "queue", "pending_approvals", "rework", "blocked", "failures", "todo",
    )
    return {key: full[key] for key in keys}


def run_command(args: argparse.Namespace) -> dict[str, Any]:
    command = args.command
    subject = args.subject
    actor = args.actor
    svc = AgentDispatchService(args.db)

    if command == "pull":
        bridge = PullAdapter(svc, subject, args.executor, args.project)
        if args.operation == "claim":
            return bridge.claim()
        packet = sys.stdin.buffer.read(131073)
        if len(packet) > 131072:
            raise CliError("worker packet too large")
        try:
            message = json.loads(packet)
        except (ValueError, RecursionError) as exc:
            raise CliError("invalid worker JSON") from exc
        fields = {"job_id", "token"}
        if args.operation == "finish":
            fields.add("report")
        if not isinstance(message, dict) or set(message) != fields:
            raise CliError("invalid worker envelope")
        return bridge.worker(args.operation, **message)

    if command == "init":
        return {"ok": True, "initialized": True, "contract_version": CONTRACT_VERSION}

    if command == "demo":
        if __package__ in (None, ""):
            from agent_dispatch.demo import run_demo  # local import keeps CLI startup small
        else:
            from .demo import run_demo

        tmpdir: tempfile.TemporaryDirectory[str] | None = None
        if args.db and args.db != "agent_dispatch.db":
            db_path = args.db
        elif os.environ.get("AGENT_DISPATCH_DB"):
            db_path = os.environ["AGENT_DISPATCH_DB"]
        else:
            tmpdir = tempfile.TemporaryDirectory(prefix="agent-dispatch-demo-")
            db_path = str(Path(tmpdir.name) / "dispatch.db")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                result = run_demo(db_path, keep=args.keep)
            result.pop("db_path", None)
            return result
        finally:
            if tmpdir is not None:
                tmpdir.cleanup()

    if command == "register-executor":
        spec = _load_json_arg(args.spec, args.spec_file, "spec")
        return svc.register_executor(subject, spec, actor=actor)

    if command == "register-pool":
        spec = _load_json_arg(args.spec, args.spec_file, "spec")
        return svc.register_quota_pool(subject, spec, actor=actor)

    if command == "report-quota":
        if (args.executor is None) == (args.pool is None):
            raise CliError("provide exactly one of --executor or --pool")
        return svc.report_quota(
            subject, executor_id=args.executor, pool_id=args.pool,
            remaining_percent=args.remaining, reset_at=args.reset_at,
            reserve_percent=args.reserve, slot_percent=args.slot,
            source=args.source, actor=actor,
        )

    if command == "submit-plan":
        plan = _load_json_arg(args.plan, args.plan_file, "plan")
        return svc.submit_plan(
            subject, plan, idempotency_key=args.key, source=args.source, actor=actor,
        )

    if command == "dispatch":
        _build_adapters(svc, args.adapters, subject)
        return svc.dispatch_once(subject, worker_id=args.worker, limit=args.limit if args.limit is not None else 1)

    if command == "poll":
        _build_adapters(svc, args.adapters, subject)
        return svc.poll_once(subject, worker_id=args.worker, limit=args.limit)

    if command == "status":
        return _status_view(svc, subject, args.project)

    if command == "summary":
        return svc.summary(subject, project_id=args.project)

    if command == "task":
        detail = svc.get_task(subject, args.task_id)
        if args.audit:
            detail = {**detail, "audit": svc.list_audit(subject, task_id=args.task_id)}
        return detail

    if command == "cancel":
        _build_adapters(svc, args.adapters, subject)
        return svc.cancel_task(subject, args.task_id, actor=actor)

    if command == "confirm-cancel":
        return svc.confirm_cancel(subject, args.task_id, actor=actor)

    if command == "pause":
        return svc.pause_task(subject, args.task_id, actor=actor)

    if command == "resume":
        return svc.resume_task(subject, args.task_id, actor=actor)

    if command == "add-requirement":
        return svc.add_requirement(subject, args.task_id, args.requirement, actor=actor)

    if command == "set-priority":
        return svc.set_priority(subject, args.task_id, args.priority, actor=actor)

    if command == "assign":
        return svc.assign_executor(subject, args.task_id, args.executor, actor=actor)

    if command == "review":
        return svc.review_result(
            subject, args.task_id, decision=args.decision, reviewer=args.reviewer,
            notes=args.notes,
        )

    if command == "verify-unknown":
        _build_adapters(svc, args.adapters, subject)
        return svc.verify_unknown(subject, args.task_id, actor=actor)

    if command == "retry-unknown":
        return svc.retry_unknown(
            subject, args.task_id, confirmed=args.confirm, reason=args.reason,
            risk_acknowledged=args.ack_risk, actor=actor,
            expected_attempt_no=args.expected_attempt_no,
        )

    if command == "export-contract":
        return svc.export_matrix_contract_example(subject)

    raise CliError(f"unknown command '{command}'")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        payload = run_command(args)
    except (DispatchError, CliError, ValueError, KeyError) as exc:
        print(json.dumps(_json_error(exc), ensure_ascii=False, indent=2, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
