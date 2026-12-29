"""EXP-09 两个传输替身：本地 HTTP 替身 + 固定无害子进程替身。

两者都实现 ``ExecutorTransport`` 的四个操作：submit / status / cancel / result。
它们只做模拟，不调用真实 Agent、不访问真实工作目录、不接生产服务。

HTTP 替身：
- 只监听 ``127.0.0.1`` 的临时端口（``port=0`` 由系统分配）；
- 路由仅 ``POST /submit``、``GET /status/<job_id>``、``POST /cancel``、``GET /result/<job_id>``；
- 只接受 JSON 信封，不接受任意 shell 或文件路径；
- 用 ``ThreadingHTTPServer`` 做“矩阵 ↔ 执行器”双向通信的最小模型。

子进程替身：
- 用固定脚本（不接收任意命令）在临时目录运行；
- 子进程行为由 ``behaviour`` 从有限集合中选择（正常 / 超时挂起 / 失败 / 迟到输出），
  由替身按 job 的 payload 显式映射，**不是**调用方传进来的命令；
- 不把用户工作目录传给子进程，只在系统临时目录下建隔离工作区。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .protocol import (
    TERMINAL_STATES,
    Ack,
    InMemoryJobTable,
    JobResult,
    JobState,
    JobStatus,
    TaskEnvelope,
    TransportError,
    utc_now,
)

# 有限的行为集合：由调度器/样例显式选择，不接受任意命令。
BEHAVIOURS = ("ok", "fail", "slow", "hang", "late", "flaky")


def _behaviour_of(task: TaskEnvelope) -> str:
    """从 payload 的合成标记里取行为；未知标记按 ok 处理。"""
    marker = task.payload.strip().split(":", 1)[0] if task.payload else ""
    return marker if marker in BEHAVIOURS else "ok"


class ExecutorTransport:
    """传输协议基类：声明四个操作。"""

    def submit(self, task: TaskEnvelope) -> Ack:  # pragma: no cover - interface
        raise NotImplementedError

    def status(self, job_id: str) -> JobStatus:  # pragma: no cover - interface
        raise NotImplementedError

    def cancel(self, job_id: str) -> JobStatus:  # pragma: no cover - interface
        raise NotImplementedError

    def result(self, job_id: str) -> JobResult:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:
        pass


class LocalHttpStubTransport(ExecutorTransport):
    """本地 HTTP 替身：矩阵通过 HTTP JSON 与它通信。

    状态机在收到 submit 后立即同步推进（可选的 ``tick`` 模拟后台执行）；
    ``result`` 只读不触发重派。
    """

    def __init__(self, *, bind_host: str = "127.0.0.1", tick_seconds: float = 0.0) -> None:
        if bind_host != "127.0.0.1":
            raise TransportError("stub must bind to 127.0.0.1 only")
        self._table = InMemoryJobTable()
        self._tick_seconds = tick_seconds
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._bound_url: str | None = None

    # --- 生命周期 -----------------------------------------------------
    def start(self) -> str:
        if self._server is not None:
            assert self._bound_url is not None
            return self._bound_url
        handler = _make_handler(self)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, name="exp09-http-stub", daemon=True)
        thread.start()
        self._server = server
        self._thread = thread
        self._bound_url = f"http://127.0.0.1:{server.server_address[1]}"
        return self._bound_url

    @property
    def url(self) -> str:
        if self._bound_url is None:
            raise TransportError("server not started")
        return self._bound_url

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    # --- 协议操作（进程内直调，同时由 HTTP 路由转发） -----------------
    def submit(self, task: TaskEnvelope) -> Ack:
        with self._lock:
            existing = self._table.lookup_idempotency(task.idempotency_key)
            if existing is not None:
                return self._table.ack(existing, duplicate=True, accepted=True, reason="idempotent")
            if task.deadline <= utc_now():
                return Ack(
                    job_id=task.job_id,
                    attempt_id=task.attempt_id,
                    idempotency_key=task.idempotency_key,
                    accepted=False,
                    duplicate=False,
                    state=JobState.FAILED,
                    reason="deadline_already_passed",
                )
            record = self._table.create(task, JobState.ACCEPTED)
            # 同步推进状态（模拟执行器立即处理）
            behaviour = _behaviour_of(task)
            self._table.transition(record, JobState.RUNNING, detail=f"behaviour={behaviour}")
            self._apply_behaviour(record, behaviour)
            return self._table.ack(record, duplicate=False, accepted=True)

    def _apply_behaviour(self, record: Any, behaviour: str) -> None:
        if behaviour == "ok":
            record.output = "stub-ok"
            self._table.transition(record, JobState.SUCCEEDED, detail="completed")
            record.exit_code = 0
        elif behaviour == "fail":
            record.error = "stub-fail"
            self._table.transition(record, JobState.FAILED, detail="simulated failure")
            record.exit_code = 1
        elif behaviour in ("slow", "late"):
            # 只有状态保持 RUNNING；结果在迟到场景里也不自动出现
            record.progress = "running"
        elif behaviour == "hang":
            # 模拟失联：状态未知，禁止自动重派
            record.state = JobState.UNKNOWN
            record.detail = "lost contact (simulated)"
        elif behaviour == "flaky":
            record.error = "transient"
            self._table.transition(record, JobState.FAILED, detail="transient failure")

    def status(self, job_id: str) -> JobStatus:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            return self._table.status(record)

    def cancel(self, job_id: str) -> JobStatus:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            if record.state not in TERMINAL_STATES:
                if record.state is JobState.UNKNOWN:
                    # 失联时本地取消无法确认外部已停 → 保持 UNKNOWN，记录取消请求
                    record.detail = "cancel_requested_unconfirmed"
                else:
                    self._table.transition(record, JobState.CANCELLED, detail="cancelled")
            return self._table.status(record)

    def result(self, job_id: str) -> JobResult:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            return self._table.result(record)

    # 供测试注入迟到结果
    def complete_late(self, job_id: str, *, ok: bool = True) -> JobResult:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            if record.state in TERMINAL_STATES:
                return self._table.result(record)
            record.output = "late-ok" if ok else ""
            record.error = "" if ok else "late-fail"
            record.exit_code = 0 if ok else 1
            self._table.transition(record, JobState.SUCCEEDED if ok else JobState.FAILED,
                                   detail="late arrival")
            return self._table.result(record)


def _make_handler(transport: LocalHttpStubTransport) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "exp09-stub/1.0"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # 静默，避免测试输出噪音

        def _send(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length else b""
            try:
                data = json.loads(raw.decode("utf-8")) if raw else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send(400, {"error": "invalid json"})
                return
            try:
                if self.path == "/submit":
                    ack = transport.submit(TaskEnvelope.from_dict(data))
                    self._send(200, ack.to_dict())
                elif self.path == "/cancel":
                    job_id = data.get("job_id")
                    if not isinstance(job_id, str):
                        raise TransportError("job_id is required")
                    self._send(200, transport.cancel(job_id).to_dict())
                else:
                    self._send(404, {"error": "unknown path"})
            except TransportError as exc:
                self._send(400, {"error": str(exc)})

        def do_GET(self) -> None:  # noqa: N802
            try:
                if self.path.startswith("/status/"):
                    job_id = self.path[len("/status/"):]
                    self._send(200, transport.status(job_id).to_dict())
                elif self.path.startswith("/result/"):
                    job_id = self.path[len("/result/"):]
                    self._send(200, transport.result(job_id).to_dict())
                else:
                    self._send(404, {"error": "unknown path"})
            except TransportError as exc:
                self._send(404, {"error": str(exc)})

    return Handler


# 固定无害脚本：只写一行、必要时睡一会儿、以固定码退出。不含任何用户输入拼接。
_CHILD_SCRIPT = """
import sys, time
behaviour, out_path, sleep_ms, code = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
if sleep_ms > 0:
    time.sleep(sleep_ms / 1000.0)
if behaviour in ("ok", "late"):
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write("child-ok")
    sys.exit(code)
if behaviour == "fail":
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write("")
    sys.exit(code)
sys.exit(code)
"""


class FixedChildProcessTransport(ExecutorTransport):
    """固定无害子进程替身。

    子进程执行的是模块内常量脚本，参数取自有限白名单（behaviour + 毫秒数 + 退出码），
    不接受任意命令字符串；工作目录在临时目录内，不访问用户工作目录。
    """

    def __init__(self, *, child_timeout_s: float = 2.0) -> None:
        self._table = InMemoryJobTable()
        self._lock = threading.Lock()
        self._child_timeout_s = child_timeout_s
        self._dirs: list[tempfile.TemporaryDirectory[str]] = []
        self._procs: dict[str, subprocess.Popen[str]] = {}

    def submit(self, task: TaskEnvelope) -> Ack:
        with self._lock:
            existing = self._table.lookup_idempotency(task.idempotency_key)
            if existing is not None:
                return self._table.ack(existing, duplicate=True, accepted=True, reason="idempotent")
            if task.deadline <= utc_now():
                return Ack(
                    job_id=task.job_id,
                    attempt_id=task.attempt_id,
                    idempotency_key=task.idempotency_key,
                    accepted=False,
                    duplicate=False,
                    state=JobState.FAILED,
                    reason="deadline_already_passed",
                )
            record = self._table.create(task, JobState.ACCEPTED)
            self._table.transition(record, JobState.RUNNING, detail="spawned")
            behaviour = _behaviour_of(task)
            if behaviour == "hang":
                record.state = JobState.UNKNOWN
                record.detail = "lost contact (simulated)"
                return self._table.ack(record, duplicate=False, accepted=True)
            workdir = tempfile.TemporaryDirectory(prefix="exp09-child-")
            self._dirs.append(workdir)
            out_path = Path(workdir.name) / f"{task.job_id}.out"
            sleep_ms = 50 if behaviour in ("slow", "late") else 0
            code = 1 if behaviour == "fail" else 0
            argv = [
                sys.executable,
                "-c",
                _CHILD_SCRIPT,
                behaviour,
                str(out_path),
                str(sleep_ms),
                str(code),
            ]
            proc = subprocess.Popen(
                argv,
                cwd=workdir.name,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            self._procs[task.job_id] = proc
            record.progress = "spawned"
            record.exit_code = None
            record.detail = f"behaviour={behaviour}"
            return self._table.ack(record, duplicate=False, accepted=True)

    def _poll(self, record: Any) -> None:
        proc = self._procs.get(record.job_id)
        if proc is None:
            return
        if record.state in TERMINAL_STATES:
            return
        code = proc.poll()
        if code is None:
            if time.monotonic() > record.updated_at.timestamp() + self._child_timeout_s:
                # 这里不真实计时（updated_at 是 wall clock），仅占位；超时由验收场景显式触发
                pass
            return
        output = ""
        for directory in self._dirs:
            path = Path(directory.name) / f"{record.job_id}.out"
            if path.exists():
                output = path.read_text(encoding="utf-8", errors="replace")
                break
        record.output = output
        record.exit_code = code
        if code == 0:
            self._table.transition(record, JobState.SUCCEEDED, detail="child exited 0")
        else:
            record.error = f"child exited {code}"
            self._table.transition(record, JobState.FAILED, detail=f"child exited {code}")

    def status(self, job_id: str) -> JobStatus:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            self._poll(record)
            return self._table.status(record)

    def cancel(self, job_id: str) -> JobStatus:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            proc = self._procs.get(job_id)
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if record.state not in TERMINAL_STATES and record.state is not JobState.UNKNOWN:
                self._table.transition(record, JobState.CANCELLED, detail="cancelled")
            elif record.state is JobState.UNKNOWN:
                record.detail = "cancel_requested_unconfirmed"
            return self._table.status(record)

    def result(self, job_id: str) -> JobResult:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            self._poll(record)
            return self._table.result(record)

    def close(self) -> None:
        for proc in self._procs.values():
            if proc.poll() is None:
                proc.kill()
        for directory in self._dirs:
            directory.cleanup()
        self._dirs.clear()
        self._procs.clear()


def make_task(
    *,
    job_id: str,
    attempt_id: str,
    idempotency_key: str,
    project_scope: str = "proj-synth",
    payload: str = "ok",
    deadline_offset_s: int = 300,
) -> TaskEnvelope:
    return TaskEnvelope(
        job_id=job_id,
        attempt_id=attempt_id,
        idempotency_key=idempotency_key,
        deadline=utc_now() + timedelta(seconds=deadline_offset_s),
        project_scope=project_scope,
        payload=payload,
    )
