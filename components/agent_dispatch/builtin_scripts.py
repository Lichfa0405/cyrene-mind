"""Built-in fixed scripts for the subprocess executor adapter.

Only the fixed names below are accepted. No user/model supplied command or
working directory is ever executed.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ALLOWED = {"ok", "fail", "slow", "bad_output"}


def _write(path: str, report: dict) -> None:
    target = Path(path)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    tmp.replace(target)


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ALLOWED:
        print("usage: builtin_scripts <ok|fail|slow|bad_output> <result_path>", file=sys.stderr)
        return 2
    name, result_path = argv[1], argv[2]
    started = time.monotonic()
    if name == "slow":
        time.sleep(30)
        _write(result_path, {"status": "succeeded", "summary": "slow script finished", "tests": [{"name": "slow", "exit_code": 0}]})
        return 0
    if name == "ok":
        time.sleep(0.01)
        _write(
            result_path,
            {
                "status": "succeeded",
                "summary": "fixed ok script completed",
                "commit_sha": None,
                "pr_url": None,
                "files": ["builtin-ok.txt"],
                "tests": [{"name": "builtin_ok", "exit_code": 0}],
                "failure_reason": None,
                "artifacts": [],
                "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
            },
        )
        return 0
    if name == "fail":
        _write(
            result_path,
            {
                "status": "failed",
                "summary": "fixed fail script completed with failure",
                "files": [],
                "tests": [{"name": "builtin_fail", "exit_code": 1}],
                "failure_reason": "builtin_script_failed",
                "artifacts": [],
                "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
            },
        )
        return 1
    # bad_output: exits 0 without writing a result file.
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
