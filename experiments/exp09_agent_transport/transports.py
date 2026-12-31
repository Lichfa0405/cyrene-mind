"""EXP-09 两个传输替身：本地 HTTP 替身 + 固定无害子进程替身 · Fix02。

⚠️ 本实验**未取得 Agent-Link 源码**；“Agent-Link 式”仅指本地 loopback HTTP
这一传输形态，不是对真实 Agent-Link 协议/实现的结论。

- ``LocalHttpStubTransport``：只监听 ``127.0.0.1`` 临时端口；HTTP 路由 JSON
  信封，统一状态机；
- ``HttpClientTransport``：通过真实 loopback HTTP 请求调用上述替身
  （submit/status/cancel/result），供对比矩阵做“真 HTTP”测量；
- ``FixedChildProcessTransport``：固定常量脚本 + 有限行为白名单，工作区在系统
  临时目录；**输出文件名由独立随机安全名生成**，``job_id`` 不进路径。

运行时（Fix01 / Fix02）：
- 运行中越过 deadline → ``TIMED_OUT``；子进程被回收（terminate → kill → wait），
  临时目录清理；
- **所有结果结算入口先检查截止时间（Fix02）**：status / result / cancel 先结算
  deadline；超时后未轮询直接收到结果仍是 ``TIMED_OUT``；
- 终态（含 UNKNOWN）不可被迟到结果改写；
- **取消竞争（Fix02）**：子进程已退出但尚未 ``poll`` 时收到 ``cancel``，先结算
  真实结果（退出码 0 → ``SUCCEEDED``，非 0 → ``FAILED``，并保留退出码与输出），
  再决定是否还允许取消；
- **子进程生命周期（Fix02）**：成功/失败也回收进程并清理临时目录；
  ``child_timeout_s`` 生效：子进程实际运行超过该秒数按 ``TIMED_OUT`` 结算；
- **迟到结果（Fix02）**：绑定 ``job_id`` + 具体 ``attempt_id``；迟到注入可观测，
  不给终态/UNKNOWN 记录改状态。
"""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
import tempfile
import threading
import time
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

# slow 行为在 HTTP 替身里的挂起时长（秒）；可在空闲期被 cancel
SLOW_FINISH_S = 0.5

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
        self._slow_timers: dict[str, threading.Timer] = {}
        self._late_ignored = 0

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
        for timer in self._slow_timers.values():
            timer.cancel()
        self._slow_timers.clear()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    # --- 协议操作 -----------------------------------------------------
    def submit(self, task: TaskEnvelope) -> Ack:
        with self._lock:
            # 先校验身份/幂等（冲突一律拒绝，不因过期而掩盖冲突）
            record, ack = self._table.submit_record(task)
            if ack.duplicate:
                return ack
            if record is None:
                return ack
            if task.deadline <= utc_now():
                # 过期提交：不执行、不计数，但登记记录供后续查询（state=FAILED）
                record.error = "deadline_already_passed"
                self._table.transition_to_final(
                    record, JobState.FAILED, detail="deadline_already_passed"
                )
                return Ack(
                    job_id=task.job_id,
                    attempt_id=task.attempt_id,
                    idempotency_key=task.idempotency_key,
                    accepted=False,
                    duplicate=False,
                    state=record.state,
                    reason="deadline_already_passed",
                )
            behaviour = _behaviour_of(task)
            if behaviour == "slow":
                # 运行中：挂起时间 worker 在空闲/超时状态下取消，不随机推进结果
                self._table.transition(record, JobState.RUNNING, detail="behaviour=slow")
                timer = threading.Timer(
                    SLOW_FINISH_S,
                    lambda jid=task.job_id: self._finish_slow(jid),
                )
                timer.daemon = True
                self._slow_timers[task.job_id] = timer
                timer.start()
                return self._table.ack(record, duplicate=False, accepted=True)
            # 会实际执行工作的行为：计入真实执行次数
            self._exec_count += 1
            self._table.transition(record, JobState.RUNNING, detail=f"behaviour={behaviour}")
            self._apply_behaviour(record, behaviour)
            return self._table.ack(record, duplicate=False, accepted=True)

    def _finish_slow(self, job_id: str) -> None:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None or record.state is not JobState.RUNNING:
                return
            record.output = "stub-ok"
            record.exit_code = 0
            self._table.transition_to_final(record, JobState.SUCCEEDED, detail="completed")

    def _cancel_timer(self, job_id: str) -> None:
        timer = self._slow_timers.pop(job_id, None)
        if timer is not None:
            timer.cancel()

    def _apply_behaviour(self, record: JobRecord, behaviour: str) -> None:
        if behaviour == "ok":
            record.output = "stub-ok"
            record.exit_code = 0
            self._table.transition_to_final(record, JobState.SUCCEEDED, detail="completed")
        elif behaviour == "fail":
            record.error = "stub-fail"
            record.exit_code = 1
            self._table.transition_to_final(record, JobState.FAILED, detail="simulated failure")
        elif behaviour == "late":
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
        if self._table.settle_deadline(record):
            self._cancel_timer(record.job_id)

    def cancel(self, job_id: str) -> JobStatus:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            if record.state is JobState.UNKNOWN:
                # 失联：本地取消无法确认外部已停 → 保持 UNKNOWN，只记录请求
                record.detail = "cancel_requested_unconfirmed"
            elif record.state not in TERMINAL_STATES:
                self._cancel_timer(job_id)
                self._table.transition_to_final(record, JobState.CANCELLED, detail="cancelled")
            return self._table.status(record)

    def result(self, job_id: str) -> JobResult:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            self._maybe_timeout(record)
            return self._table.result(record)

    # 供测试注入迟到结果（Fix02：绑定具体 attempt，旧尝试不得污染新尝试）
    def complete_late(
        self, job_id: str, *, attempt_id: str = "", ok: bool = True
    ) -> JobResult:
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            # Fix03：attempt_id 缺失/空白/错误编号一律忽略（不改写状态与结果）
            if not isinstance(attempt_id, str) or attempt_id.strip() == "" \
                    or record.attempt_id != attempt_id:
                self._late_ignored += 1
                return self._table.result(record)
            # Fix02：所有结果结算入口先检查截止时间：超时后未轮询就收到结果仍是 TIMED_OUT
            self._maybe_timeout(record)
            if record.state in FINAL_STATES:
                # 终态不可变：迟到结果不得改写
                self._late_ignored += 1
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

    @property
    def late_ignored_count(self) -> int:
        with self._lock:
            return self._late_ignored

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
    - ``child_timeout_s`` 生效：子进程实际运行超过该秒数按 ``TIMED_OUT`` 结算；
    - 所有结果结算入口先 ``settle_deadline``（Fix02）；
    - 子进程已退出但尚未 poll 时收到 cancel：先结算真实结果（0 → SUCCEEDED，
      非 0 → FAILED，保留 exit_code 与输出），不得用宽松断言掩盖；
    - 成功/失败/超时/取消都会回收进程并清理临时目录。
    """

    def __init__(self, *, child_timeout_s: float = 2.0) -> None:
        if not isinstance(child_timeout_s, (int, float)) or child_timeout_s <= 0:
            raise TransportError("child_timeout_s must be a positive number")
        self._table = InMemoryJobTable()
        self._lock = threading.Lock()
        self._child_timeout_s = float(child_timeout_s)
        self._dirs: dict[str, tempfile.TemporaryDirectory[str]] = {}
        self._outputs: dict[str, Path] = {}
        self._procs: dict[str, subprocess.Popen[str]] = {}
        # 每个 job 当前尝试的身份与启动信息：迟到注入按 (job_id, attempt_id) 绑定
        self._pending: dict[str, dict[str, Any]] = {}
        self._exec_count = 0
        self._reaped: list[int] = []  # 记录已回收进程的 returncode，供验证
        self._late_ignored = 0

    def submit(self, task: TaskEnvelope) -> Ack:
        with self._lock:
            record, ack = self._table.submit_record(task)
            if ack.duplicate or record is None:
                return ack
            if task.deadline <= utc_now():
                record.error = "deadline_already_passed"
                self._table.transition_to_final(
                    record, JobState.FAILED, detail="deadline_already_passed"
                )
                return Ack(
                    job_id=task.job_id,
                    attempt_id=task.attempt_id,
                    idempotency_key=task.idempotency_key,
                    accepted=False,
                    duplicate=False,
                    state=record.state,
                    reason="deadline_already_passed",
                )
            behaviour = _behaviour_of(task)
            if behaviour == "hang":
                # 失联：不执行真实工作、不计执行次数
                self._table.transition(record, JobState.RUNNING, detail="behaviour=hang")
                self._table.mark_unknown(record, detail="lost contact (simulated)")
                return self._table.ack(record, duplicate=False, accepted=True)
            self._exec_count += 1
            self._table.transition(record, JobState.RUNNING, detail="spawned")
            workdir = tempfile.TemporaryDirectory(prefix="exp09-child-")
            self._dirs[task.job_id] = workdir
            out_name = _safe_output_name(task)
            out_path = Path(_check_inside(Path(workdir.name), Path(workdir.name) / out_name))
            self._outputs[task.job_id] = out_path
            # Fix03：slow 必须真的慢于运行时限（否则无法区分“真超时”与“快完成”）
            if behaviour == "slow":
                sleep_ms = int(self._child_timeout_s * 2000) + 200
            elif behaviour == "late":
                sleep_ms = 80
            else:
                sleep_ms = 0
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
            self._pending[task.job_id] = {
                "attempt_id": task.attempt_id,
                "started_at": time.monotonic(),
                # Fix03：子进程完成时刻（由 watchdog 线程 poll 后写入），
                # 用于区分“真的运行超时”和“查询来晚了”。
                "finished_at": None,
                "spawned": True,
            }
            self._start_child_watchdog(task.job_id, proc, task.attempt_id)
            record.progress = "spawned"
            record.detail = f"behaviour={behaviour}"
            return self._table.ack(record, duplicate=False, accepted=True)

    def _start_child_watchdog(
        self, job_id: str, proc: subprocess.Popen[str], attempt_id: str
    ) -> None:
        """Fix03：后台观察子进程完成时刻。

        只记录 ``finished_at``（monotonic），不结算状态、不改状态机；
        结算仍由 status/result/cancel 入口完成。
        """

        def watch() -> None:
            try:
                proc.wait()
            except Exception:  # noqa: BLE001
                return
            done = time.monotonic()
            pending = self._pending.get(job_id)
            if pending is not None and pending.get("attempt_id") == attempt_id:
                if pending.get("finished_at") is None:
                    pending["finished_at"] = done

        thread = threading.Thread(target=watch, name=f"exp09-watch-{job_id}", daemon=True)
        thread.start()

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
        self._pending.pop(job_id, None)

    def _check_child_timeout(self, record: JobRecord) -> bool:
        """``child_timeout_s`` 生效：子进程实际运行超过该秒数 → TIMED_OUT。"""
        pending = self._pending.get(record.job_id)
        if pending is None or pending.get("attempt_id") != record.attempt_id:
            return False
        if record.state in FINAL_STATES:
            return False
        # Fix03：判断“子进程是否运行超时”，必须用子进程自己的完成时刻，
        # 不能用查询时刻（查询延迟不是运行超时）。
        proc = self._procs.get(record.job_id)
        if proc is not None and proc.poll() is not None:
            # 已结束：子进程已退出，走真实结果结算（退出码 0/非 0），
            # 除非它确实运行超过了 child_timeout_s（见下）。
            finished = pending.get("finished_at")
            if finished is None:
                finished = time.monotonic()
                pending["finished_at"] = finished
            if finished - pending["started_at"] > self._child_timeout_s:
                if self._table.transition_to_final(
                    record, JobState.TIMED_OUT, detail="child_timeout_s exceeded"
                ):
                    self._reap(record.job_id)
                return True
            return False
        # 仍在运行：看它是否已经跑超时
        if time.monotonic() - pending["started_at"] > self._child_timeout_s:
            if self._table.transition_to_final(
                record, JobState.TIMED_OUT, detail="child_timeout_s exceeded"
            ):
                self._reap(record.job_id)
            return True
        return False

    def _maybe_timeout(self, record: JobRecord) -> None:
        if self._table.settle_deadline(record):
            self._reap(record.job_id)

    def _settle_ended_child(self, record: JobRecord) -> bool:
        """子进程已退出则结算真实结果；返回是否完成了一次结算。"""
        proc = self._procs.get(record.job_id)
        if proc is None:
            return False
        code = proc.poll()
        if code is None:
            return False
        output = self._read_output(record.job_id)
        record.output = output
        record.exit_code = code
        if code == 0:
            self._table.transition_to_final(record, JobState.SUCCEEDED, detail="child exited 0")
        else:
            record.error = f"child exited {code}"
            self._table.transition_to_final(record, JobState.FAILED, detail=f"child exited {code}")
        self._reap(record.job_id)
        return True

    def _poll(self, record: JobRecord) -> None:
        if record.state in FINAL_STATES:
            return
        self._maybe_timeout(record)
        if record.state in FINAL_STATES:
            return
        if self._check_child_timeout(record):
            return
        self._settle_ended_child(record)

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
            # Fix02：先结算截止时间与已退出子进程的真实结果，再决定是否取消
            self._maybe_timeout(record)
            if self._check_child_timeout(record):
                return self._table.status(record)
            if self._settle_ended_child(record):
                # 已退出：退出码 0 → SUCCEEDED，非 0 → FAILED；保留退出码与输出
                return self._table.status(record)
            if record.state is JobState.UNKNOWN:
                record.detail = "cancel_requested_unconfirmed"
                return self._table.status(record)
            if record.state in TERMINAL_STATES:
                return self._table.status(record)
            proc = self._procs.get(job_id)
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            if record.state not in FINAL_STATES:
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

    def inject_late_result(
        self, job_id: str, attempt_id: str, *, ok: bool = True
    ) -> dict[str, Any]:
        """Fix02：可验证的迟到结果注入（绑定 job_id + attempt_id）。

        与真实子进程无关的**模拟**机制：只对仍在运行、且 attempt 匹配的当前
        记录生效；终态/UNKNOWN 一律忽略（不改写）；超时未轮询的记录仍按
        ``TIMED_OUT`` 结算，注入不算成功。返回是否改写及其原因，供场景断言。
        """
        with self._lock:
            record = self._table.lookup(job_id)
            if record is None:
                raise TransportError(f"unknown job_id: {job_id}")
            if record.attempt_id != attempt_id:
                self._late_ignored += 1
                return {
                    "applied": False,
                    "reason": "attempt_mismatch",
                    "state": record.state.value,
                }
            # Fix03：先执行子进程时限检查——子进程已运行超过 child_timeout_s
            # 时判超时、拒绝注入并回收进程；迟到结果不得改写。
            if self._check_child_timeout(record):
                self._late_ignored += 1
                return {
                    "applied": False,
                    "reason": "child_timeout",
                    "state": record.state.value,
                }
            # 所有结果结算入口先检查截止时间：超时后未轮询收到结果仍 TIMED_OUT
            self._maybe_timeout(record)
            # The child may have exited before the first poll. Its real outcome wins.
            if record.state not in FINAL_STATES:
                self._settle_ended_child(record)
            if record.state in FINAL_STATES:
                self._late_ignored += 1
                return {
                    "applied": False,
                    "reason": f"terminal:{record.state.value}",
                    "state": record.state.value,
                }
            record.output = "late-ok" if ok else ""
            record.error = "" if ok else "late-fail"
            record.exit_code = 0 if ok else 1
            self._table.transition_to_final(
                record,
                JobState.SUCCEEDED if ok else JobState.FAILED,
                detail="late arrival (simulated injection)",
            )
            self._reap(job_id)
            return {"applied": True, "reason": "applied", "state": record.state.value}

    @property
    def exec_count(self) -> int:
        with self._lock:
            return self._exec_count

    @property
    def reaped_count(self) -> int:
        with self._lock:
            return len(self._reaped)

    @property
    def late_ignored_count(self) -> int:
        with self._lock:
            return self._late_ignored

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
            self._pending.clear()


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
