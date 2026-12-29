"""One-shot POSIX bridge. The operator selects the attempt and the fixed runner."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from .errors import DispatchError
from .models import require_id
from .pull import PullAdapter
from .service import AgentDispatchService

_CHECK = """import sys
try:
    compile(sys.stdin.read(), '<submission>', 'exec')
except (SyntaxError, ValueError, OverflowError):
    sys.exit(3)
"""


def _stop(proc):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            continue
    proc.wait(timeout=3)


def _run(bridge, runner, executable, claim, directory):
    job, token = claim["job_id"], claim["token"]
    task = claim["task"]
    env = {"PATH": os.defpath, "LANG": "C.UTF-8", "HOME": str(directory)}
    output = directory / "answer.txt"
    if runner == "syntax":
        command = [sys.executable, "-I", "-S", "-c", _CHECK]
        data = task["description"]
    else:
        env["CODEX_HOME"] = str(
            Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser().resolve()
        )
        command = [
            executable,
            "exec",
            "--sandbox",
            "read-only",
            "--ephemeral",
            "--disable",
            "shell_tool",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--output-last-message",
            str(output),
            "-",
        ]
        data = (
            "Review only the supplied JSON task. Do not use tools, access files or take actions. "
            "Return a concise text proposal for human review, at most 3500 characters.\n"
            + json.dumps(task, ensure_ascii=False)
        )
    with tempfile.TemporaryFile(dir=directory) as source:
        source.write(data.encode())
        source.seek(0)
        if bridge.worker("check", job, token)["stop"]:
            return bridge.worker("stopped", job, token)
        proc = subprocess.Popen(
            command,
            stdin=source,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=directory,
            env=env,
            start_new_session=True,
        )
        try:
            while True:
                try:
                    code = proc.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    if bridge.worker("check", job, token)["stop"]:
                        _stop(proc)
                        return bridge.worker("stopped", job, token)
        finally:
            if proc.poll() is None:
                _stop(proc)
        if bridge.worker("check", job, token)["stop"]:
            return bridge.worker("stopped", job, token)
        if runner == "syntax" and code in (0, 3):
            report = {
                "status": "succeeded" if code == 0 else "failed",
                "summary": "Python syntax valid" if code == 0 else "Python syntax invalid",
                "tests": [{"name": "compile-only", "exit_code": code}],
            }
        elif runner == "codex" and code == 0 and output.is_file() and not output.is_symlink():
            with output.open(encoding="utf8") as f:
                answer = f.read(4001)
            if not answer.strip() or len(answer) > 4000:
                return {"state": "unconfirmed"}
            report = {"status": "succeeded", "summary": answer}
        else:
            return {"state": "unconfirmed"}
        return bridge.worker("finish", job, token, report)


def run(bridge, runner, attempt):
    require_id(attempt, "attempt")
    if os.name != "posix" or runner not in ("syntax", "codex"):
        raise ValueError("unsupported runner")
    executable = None
    if runner == "codex":
        executable = shutil.which("codex")
        if not executable or not os.path.isabs(executable):
            raise ValueError("codex unavailable")

    def supports(task):
        if runner == "syntax":
            return (
                task["required_capabilities"] == ["python_syntax"]
                and task["required_tools"] == []
                and bool(task["description"].strip())
                and set(task["acceptance_rules"]) == {"summary_present", "tests_passed"}
            )
        return (
            task["required_capabilities"] == ["text_review"]
            and not task["required_tools"]
            and task["acceptance_rules"] == ["summary_present"]
        )

    with tempfile.TemporaryDirectory(prefix="dispatch-") as directory:
        claim = bridge.claim(accept=supports, attempt=attempt)
        if not claim["claimed"]:
            return {"state": "not_claimed"}
        return _run(bridge, runner, executable, claim, Path(directory))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("db", "subject", "project", "executor", "approve-attempt"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--runner", choices=["syntax", "codex"], required=True)
    args = parser.parse_args()
    try:
        svc = AgentDispatchService(args.db)
        bridge = PullAdapter(svc, args.subject, args.executor, args.project)
        result = run(bridge, args.runner, args.approve_attempt)
    except (DispatchError, ValueError, OSError, subprocess.SubprocessError):
        result = {"state": "unconfirmed"}
    print(json.dumps(result))
    return 0 if result["state"] == "succeeded" else 2


if __name__ == "__main__":
    sys.exit(main())
