"""EXP-09 两个传输替身：本地 HTTP 替身 + 固定无害子进程替身 · Fix01。

⚠️ 本实验**未取得 Agent-Link 源码**；“Agent-Link 式”仅指本地 loopback HTTP
这一传输形态，不是对真实 Agent-Link 协议/实现的结论。

- ``LocalHttpStubTransport``：只监听 ``127.0.0.1`` 临时端口；HTTP 路由 JSON
  信封，统一状态机；
- ``HttpClientTransport``：通过真实 loopback HTTP 请求调用上述替身
  （submit/status/cancel/result），供对比矩阵做“真 HTTP”测量；
- ``FixedChildProcessTransport``：固定常量脚本 + 有限行为白名单，工作区在系统
  临时目录；**输出文件名由独立随机安全名生成**，``job_id`` 不进路径。

运行时（Fix01）：
- 运行中越过 deadline → ``TIMED_OUT``；子进程被回收（terminate → kill → wait），
  临时目录清理；
- 终态（含 UNKNOWN）不可被迟到结果改写；
- 子进程已退出但尚未 ``poll`` 时收到 ``cancel``：不再把它当 running，按已结束
  回收（终态），后续 result 只读。
"""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .protocol import (
    FINAL_STATES,
    TERMINAL_STATES,
    Ack,
    InMemoryJobTable,
    JobRecord,
    JobResult,
    JobState,
    JobStatus,
    TaskEnvelope,
    TransportError,
    utc_now,
)

# 有限的行为集合：由调度器/样例显式选择，不接受任意命令。
BEHAVIOURS = ("ok", "fail", "slow", "hang", "late", "flaky")

# 输出文件名只含这些字符才被接受；否则使用随机安全名（job_id 从不拼进路径）。
_SAFE_NAME_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_."
)


def _behaviour_of(task: TaskEnvelope) -> str:
    """从 payload 的合成标记里取行为；未知标记按 ok 处理。"""
    marker = task.payload.strip().split(":", 1)[0] if task.payload else ""
    return marker if marker in BEHAVIOURS else "ok"


def _safe_output_name(task: TaskEnvelope) -> str:
    """独立生成的安全输出文件名：job_id 不进路径，只用于记录。"""
    # 使用随机 token，与 job_id 完全解耦；文件名长度固定可控。
    return f"out-{secrets.token_hex(16)}.dat"


def _check_inside(workdir: Path, candidate: Path) -> str:
    """确保候选路径落在给定隔离目录内（不接受任意路径）。"""
    root = workdir.resolve()
    resolved = candidate.resolve()
    if resolved.parent != root:
        raise TransportError("output path escaped the isolated temp directory")
    return str(resolved)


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
    """本地 HTTP 替身：矩阵通过 loopback HTTP JSON 与它通信。

    ``submit`` 同步推进状态（可选 ``tick``）；``result`` 只读不触发重派。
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
        self._exec_count = 0  # 真实“执行/提交”计数，供“禁止固定布尔值”验证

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

    # --- 协议操作 -----------------------------------------------------
    def submit(self, task: TaskEnvelope) -> Ack:
        with self._lock:
            if task.deadline <= utc_now():
                # 身份冲突优先于 deadline？这里先判 deadline：已过期提交必拒。
                # 幂等键命中同身份时仍返回 duplicate（同一次提交的重试）。
                existing = self._table.lookup_idempotency(task.idempotency_key)
                if existing is not None and existing.identity == task.identity \
                        and existing.attempt_no == task.attempt_no:
                    return self._table.ack(existing, duplicate=True, accepted=True,
                                           reason="idempotent")
                return Ack(
                    job_id=task.job_id,
                    attempt_id=task.attempt_id,
                    idempotency_key=task.idempotency_key,
                    accepted=False,
                    duplicate=False,
                    state=JobState.FAILED,
                    reason="deadline_already_passed",
                )
            record, ack = self._table.submit_record(task)
            if record is None:
                return ack
            if ack.duplicate:
                return ack
            self._exec_count += 1
            behaviour = _behaviour_of(task)
            self._table.transition(record, JobState.RUNNING, detail=f"behaviour={behaviour}")
            self._apply_behaviour(record, behaviour)
            # 重新读取状态（_apply_behaviour 可能已经转终态/unknown）
            return self._table.ack(record, duplicate=False, accepted=True)

    def _apply_behaviour(self, record: JobRecord, behaviour: str) -> None:
        if behaviour == "ok":
            record.output = "stub-ok"
            record.exit_code = 0
            self._table.transition_to_final(record, JobState.SUCCEEDED, detail="completed")
        elif behaviour == "fail":
            record.error = "stub-fail"
            record.exit_code = 1
            self._table.transition_to_final(record, JobState.FAILED, detail="simulated failure")
        elif behaviour in ("slow", "late"):
            record.progress = "running"
        elif behaviour == "hang":
            self._table.mark_unknown(record, detail="lost contact (simulated)")
        elif behaviour == "flaky":
            record.error = "transient"
            self._table.transition_to_final(record, JobState.FAILED, detail="transient failure")

    def status(self, job_id: str) -> JobStatus:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            self._maybe_timeout(record)
            return self._table.status(record)

    def _maybe_timeout(self, record: JobRecord) -> None:
        if record.state in FINAL_STATES:
            return
        if utc_now() > record.deadline:
            self._table.transition_to_final(record, JobState.TIMED_OUT,
                                            detail="deadline exceeded while running")

    def cancel(self, job_id: str) -> JobStatus:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            if record.state is JobState.UNKNOWN:
                # 失联：本地取消无法确认外部已停 → 保持 UNKNOWN，只记录请求
                record.detail = "cancel_requested_unconfirmed"
            elif record.state not in TERMINAL_STATES:
                self._table.transition_to_final(record, JobState.CANCELLED, detail="cancelled")
            return self._table.status(record)

    def result(self, job_id: str) -> JobResult:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            self._maybe_timeout(record)
            return self._table.result(record)

    # 供测试注入迟到结果
    def complete_late(self, job_id: str, *, ok: bool = True) -> JobResult:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            if record.state in FINAL_STATES:
                # 终态不可变：迟到结果不得改写
                return self._table.result(record)
            record.output = "late-ok" if ok else ""
            record.error = "" if ok else "late-fail"
            record.exit_code = 0 if ok else 1
            self._table.transition_to_final(
                record, JobState.SUCCEEDED if ok else JobState.FAILED, detail="late arrival"
            )
            return self._table.result(record)

    @property
    def exec_count(self) -> int:
        with self._lock:
            return self._exec_count

    # --- HTTP 客户端（真实 loopback 请求） -----------------------------
    def http_submit(self, task: TaskEnvelope) -> Ack:
        payload = _http_post(f"{self.url}/submit", task.to_dict())
        return Ack(**_ack_from_dict(payload))

    def http_status(self, job_id: str) -> JobStatus:
        payload = _http_get(f"{self.url}/status/{job_id}")
        return JobStatus(
            job_id=payload["job_id"],
            attempt_id=payload["attempt_id"],
            idempotency_key=payload["idempotency_key"],
            state=JobState(payload["state"]),
            progress=payload.get("progress", ""),
            detail=payload.get("detail", ""),
        )

    def http_cancel(self, job_id: str) -> JobStatus:
        payload = _http_post(f"{self.url}/cancel", {"job_id": job_id})
        return JobStatus(
            job_id=payload["job_id"],
            attempt_id=payload["attempt_id"],
            idempotency_key=payload["idempotency_key"],
            state=JobState(payload["state"]),
            progress=payload.get("progress", ""),
            detail=payload.get("detail", ""),
        )

    def http_result(self, job_id: str) -> JobResult:
        payload = _http_get(f"{self.url}/result/{job_id}")
        return JobResult(
            job_id=payload["job_id"],
            attempt_id=payload["attempt_id"],
            idempotency_key=payload["idempotency_key"],
            known=payload["known"],
            state=JobState(payload["state"]),
            output=payload.get("output", ""),
            error=payload.get("error", ""),
            exit_code=payload.get("exit_code"),
        )


def _ack_from_dict(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "job_id": payload["job_id"],
        "attempt_id": payload["attempt_id"],
        "idempotency_key": payload["idempotency_key"],
        "accepted": payload["accepted"],
        "duplicate": payload["duplicate"],
        "state": JobState(payload["state"]),
        "reason": payload.get("reason", ""),
    }


def _http_post(url: str, body: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise TransportError(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')}") from exc
    except urllib.error.URLError as exc:
        raise TransportError(f"HTTP request failed: {exc}") from exc


def _http_get(url: str) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise TransportError(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')}") from exc
    except urllib.error.URLError as exc:
        raise TransportError(f"HTTP request failed: {exc}") from exc


class HttpClientTransport(ExecutorTransport):
    """真实走 loopback HTTP 的客户端（submit/status/cancel/result 四操作全走 HTTP）。"""

    def __init__(self, stub: LocalHttpStubTransport) -> None:
        self._stub = stub

    def submit(self, task: TaskEnvelope) -> Ack:
        return self._stub.http_submit(task)

    def status(self, job_id: str) -> JobStatus:
        return self._stub.http_status(job_id)

    def cancel(self, job_id: str) -> JobStatus:
        return self._stub.http_cancel(job_id)

    def result(self, job_id: str) -> JobResult:
        return self._stub.http_result(job_id)

    @property
    def exec_count(self) -> int:
        return self._stub.exec_count


def _make_handler(transport: LocalHttpStubTransport) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "exp09-stub/2.0"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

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

    - 子进程执行模块内常量脚本；参数取自有限白名单（behaviour + 毫秒数 + 退出码）；
    - 工作目录是系统临时目录下的独立目录；**输出文件名独立随机生成**，
      ``job_id`` 不参与路径；
    - 运行中越过 deadline → 终止并回收子进程，状态 ``TIMED_OUT``；
    - 子进程已退出但尚未 poll 时收到 cancel：按已结束回收，不进 running 语义。
    """

    def __init__(self, *, child_timeout_s: float = 2.0) -> None:
        self._table = InMemoryJobTable()
        self._lock = threading.Lock()
        self._child_timeout_s = child_timeout_s
        self._dirs: dict[str, tempfile.TemporaryDirectory[str]] = {}
        self._outputs: dict[str, Path] = {}
        self._procs: dict[str, subprocess.Popen[str]] = {}
        self._exec_count = 0
        self._reaped: list[int] = []  # 记录已回收进程的 returncode，供验证

    def submit(self, task: TaskEnvelope) -> Ack:
        with self._lock:
            if task.deadline <= utc_now():
                existing = self._table.lookup_idempotency(task.idempotency_key)
                if existing is not None and existing.identity == task.identity \
                        and existing.attempt_no == task.attempt_no:
                    return self._table.ack(existing, duplicate=True, accepted=True,
                                           reason="idempotent")
                return Ack(
                    job_id=task.job_id,
                    attempt_id=task.attempt_id,
                    idempotency_key=task.idempotency_key,
                    accepted=False,
                    duplicate=False,
                    state=JobState.FAILED,
                    reason="deadline_already_passed",
                )
            record, ack = self._table.submit_record(task)
            if record is None or ack.duplicate:
                return ack
            self._exec_count += 1
            self._table.transition(record, JobState.RUNNING, detail="spawned")
            behaviour = _behaviour_of(task)
            if behaviour == "hang":
                self._table.mark_unknown(record, detail="lost contact (simulated)")
                return self._table.ack(record, duplicate=False, accepted=True)
            workdir = tempfile.TemporaryDirectory(prefix="exp09-child-")
            self._dirs[task.job_id] = workdir
            out_name = _safe_output_name(task)
            out_path = Path(_check_inside(Path(workdir.name), Path(workdir.name) / out_name))
            self._outputs[task.job_id] = out_path
            sleep_ms = 80 if behaviour in ("slow", "late") else 0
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
            record.detail = f"behaviour={behaviour}"
            return self._table.ack(record, duplicate=False, accepted=True)

    def _read_output(self, job_id: str) -> str:
        path = self._outputs.get(job_id)
        if path is None or not path.exists():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def _reap(self, job_id: str) -> None:
        """回收已结束进程并清理临时目录。"""
        proc = self._procs.pop(job_id, None)
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            self._reaped.append(proc.returncode if proc.returncode is not None else -1)
        directory = self._dirs.pop(job_id, None)
        if directory is not None:
            try:
                directory.cleanup()
            except OSError:
                pass
        self._outputs.pop(job_id, None)

    def _maybe_timeout(self, record: JobRecord) -> None:
        if record.state in FINAL_STATES:
            return
        if utc_now() > record.deadline:
            self._table.transition_to_final(record, JobState.TIMED_OUT,
                                            detail="deadline exceeded while running")
            self._reap(record.job_id)

    def _poll(self, record: JobRecord) -> None:
        if record.state in FINAL_STATES:
            return
        proc = self._procs.get(record.job_id)
        if proc is None:
            return
        self._maybe_timeout(record)
        if record.state in FINAL_STATES:
            return
        code = proc.poll()
        if code is None:
            return
        output = self._read_output(record.job_id)
        record.output = output
        record.exit_code = code
        if code == 0:
            self._table.transition_to_final(record, JobState.SUCCEEDED,
                                            detail="child exited 0")
        else:
            record.error = f"child exited {code}"
            self._table.transition_to_final(record, JobState.FAILED,
                                            detail=f"child exited {code}")
        self._reap(record.job_id)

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
            if record.state is JobState.UNKNOWN:
                record.detail = "cancel_requested_unconfirmed"
                return self._table.status(record)
            proc = self._procs.get(job_id)
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            elif proc is not None:
                # 已退出但尚未 poll：取消不代表“没跑过”，按已结束回收，不再当 running
                pass
            if record.state not in TERMINAL_STATES:
                self._table.transition_to_final(record, JobState.CANCELLED, detail="cancelled")
            self._reap(job_id)
            return self._table.status(record)

    def result(self, job_id: str) -> JobResult:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            self._poll(record)
            return self._table.result(record)

    @property
    def exec_count(self) -> int:
        with self._lock:
            return self._exec_count

    @property
    def reaped_count(self) -> int:
        with self._lock:
            return len(self._reaped)

    def close(self) -> None:
        with self._lock:
            for job_id in list(self._procs):
                proc = self._procs.get(job_id)
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2.0)
            for job_id in list(self._dirs):
                self._reap(job_id)
            self._procs.clear()
            self._dirs.clear()
            self._outputs.clear()


def make_task(
    *,
    job_id: str,
    attempt_id: str,
    idempotency_key: str,
    project_scope: str = "proj-synth",
    payload: str = "ok",
    deadline_offset_s: int = 300,
    attempt_no: int = 1,
) -> TaskEnvelope:
    return TaskEnvelope(
        job_id=job_id,
        attempt_id=attempt_id,
        idempotency_key=idempotency_key,
        deadline=utc_now() + timedelta(seconds=deadline_offset_s),
        project_scope=project_scope,
        attempt_no=attempt_no,
        payload=payload,
    )
