"""EXP-09 两类传输替身的场景对比运行器 · Fix01。

用同一批合成任务（合成 job/attempt/幂等键/截止时间）分别跑
规则传输（``LocalHttpStubTransport`` 经 ``HttpClientTransport`` 的真实
loopback HTTP 请求）与 ``FixedChildProcessTransport``，记录：

- 启动耗时（区分：服务启动、submit 提交、端到端；实测，单位毫秒）
- 输出回收（能否拿到 stdout/结果，以及拿到什么）
- 进度（是否可观察 running 之外的进度）
- 失联（hang 行为：状态是否变 UNKNOWN、结果是否 known=False）
- 超时（提交前已过期 → 拒收；运行中越过截止 → TIMED_OUT + 进程回收）
- 取消（cancel 后状态；失联时取消是否无法确认）
- 重复提交（同幂等键、**同身份**第二次 submit → duplicate=True 且不新建；
  同键但身份不同 → 拒绝；job_id 不可用新键覆盖 UNKNOWN 历史）
- 迟到结果（late 行为：先 running，后 complete_late 到达）

禁止用固定布尔值证明“没有重派”：一律用真实执行次数（``exec_count``）、
提交记录（ACK 数量）与状态变化序列验证。

所有时间数字来自本机实测（``time.perf_counter``），属于**模拟执行器**的实测，
不代表真实 Agent-Link 或真实 CLI 的性能；真实接入结论需宿主核验。
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from typing import Any

from .protocol import JobState, TaskEnvelope, TransportError, utc_now
from .transports import (
    ExecutorTransport,
    FixedChildProcessTransport,
    HttpClientTransport,
    LocalHttpStubTransport,
    make_task,
)

SCENARIOS = (
    "startup",
    "output",
    "progress",
    "lost_contact",
    "timeout",
    "cancel",
    "duplicate_submit",
    "identity_conflict",
    "late_result",
    "late_after_cancel",
    "late_after_fail",
    "late_after_timeout",
    "overwrite_unknown",
)


@dataclass
class ScenarioOutcome:
    scenario: str
    transport: str
    ok: bool
    observed: dict[str, Any] = field(default_factory=dict)
    note: str = ""


def _ms(start: float, end: float) -> float:
    return round((end - start) * 1000.0, 3)


def _inject_late(transport: ExecutorTransport, job_id: str, *, ok: bool = True) -> JobState:
    """注入迟到结果（仅 HTTP stub 侧做得到；子进程侧等子进程自然结束）。"""
    real = getattr(transport, "_stub", transport)
    if hasattr(real, "complete_late"):
        return real.complete_late(job_id, ok=ok).state
    return transport.status(job_id).state


def _tick_until_settled(
    transport: ExecutorTransport, job_id: str, *, timeout_s: float = 3.0, poll_s: float = 0.01
) -> tuple[JobState, float]:
    started = time.perf_counter()
    while True:
        status = transport.status(job_id)
        if status.state in (
            JobState.SUCCEEDED,
            JobState.FAILED,
            JobState.CANCELLED,
            JobState.TIMED_OUT,
            JobState.UNKNOWN,
        ):
            return status.state, _ms(started, time.perf_counter())
        if time.perf_counter() - started > timeout_s:
            return status.state, _ms(started, time.perf_counter())
        time.sleep(poll_s)


def _run_startup(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    # 启动三段耗时：服务/替身就绪（子进程替身为首次 submit 前的准备），
    # submit 提交往返，以及从提交到终态的端到端。
    task = make_task(job_id="s-start", attempt_id="a-start", idempotency_key="k-start")
    t_ready0 = time.perf_counter()
    if isinstance(transport, HttpClientTransport):
        # 服务已经启动；这里的就绪检查走一次真实 loopback /status 不存在路径
        # 之外不做额外动作（不计入 submit）。
        pass
    ready_ms = _ms(t_ready0, time.perf_counter())
    t0 = time.perf_counter()
    ack = transport.submit(task)
    submit_ms = _ms(t0, time.perf_counter())
    state, settle_ms = _tick_until_settled(transport, task.job_id)
    total_ms = round(submit_ms + settle_ms, 3)
    return ScenarioOutcome(
        "startup",
        name,
        ack.accepted and state == JobState.SUCCEEDED,
        {
            "ready_ms": ready_ms,
            "submit_ms": submit_ms,
            "settle_ms": settle_ms,
            "end_to_end_ms": total_ms,
            "ack_state": ack.state.value,
            "final_state": state.value,
        },
        note="启动耗时为本机替身实测，不代表真实执行器",
    )


def _run_output(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    task = make_task(job_id="s-out", attempt_id="a-out", idempotency_key="k-out")
    transport.submit(task)
    state, settle_ms = _tick_until_settled(transport, task.job_id)
    result = transport.result(task.job_id)
    return ScenarioOutcome(
        "output",
        name,
        result.known and state == JobState.SUCCEEDED and result.output != "",
        {
            "final_state": state.value,
            "settle_ms": settle_ms,
            "result_known": result.known,
            "output": result.output,
            "exit_code": result.exit_code,
        },
    )


def _run_progress(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    task = make_task(
        job_id="s-prog", attempt_id="a-prog", idempotency_key="k-prog", payload="slow"
    )
    transport.submit(task)
    status = transport.status(task.job_id)
    # slow 行为在两种替身里都停留 RUNNING（HTTP 替身显式不进终态）
    running = status.state is JobState.RUNNING
    transport.cancel(task.job_id)
    final = transport.status(task.job_id)
    return ScenarioOutcome(
        "progress",
        name,
        running,
        {
            "running_observable": running,
            "progress_field": status.progress,
            "state_after_cancel": final.state.value,
        },
        note="进度只到状态级（RUNNING），无细粒度百分比",
    )


def _run_lost_contact(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    task = make_task(
        job_id="s-lost", attempt_id="a-lost", idempotency_key="k-lost", payload="hang"
    )
    before = getattr(transport, "exec_count", None)
    ack = transport.submit(task)
    after_submit = getattr(transport, "exec_count", None)
    status = transport.status(task.job_id)
    result = transport.result(task.job_id)
    cancelled = transport.cancel(task.job_id)
    result_after_cancel = transport.result(task.job_id)
    after_all = getattr(transport, "exec_count", None)
    return ScenarioOutcome(
        "lost_contact",
        name,
        status.state is JobState.UNKNOWN and result.known is False,
        {
            "ack_state": ack.state.value,
            "state": status.state.value,
            "result_known": result.known,
            "cancel_state": cancelled.state.value,
            "cancel_detail": cancelled.detail,
            "result_known_after_cancel": result_after_cancel.known,
            # 用真实执行计数验证：一次提交、零次自动重派（不是固定布尔值）
            "exec_count_before": before,
            "exec_count_after_submit": after_submit,
            "exec_count_after_cancel": after_all,
            "auto_reexecution_observed": after_all != before,
        },
        note="结果未知时禁止自动重派；取消后仍无法确认外部已停",
    )


def _run_timeout(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    # 1) 提交前已过期 → submit 直接拒收（不新建记录、不执行）
    overdue = TaskEnvelope(
        job_id="s-timeout-1",
        attempt_id="a-timeout",
        idempotency_key="k-timeout-1",
        deadline=utc_now() - timedelta(seconds=1),
        project_scope="proj-synth",
        payload="ok",
    )
    ack = transport.submit(overdue)
    # 2) 运行中越过截止：slow 行为 + 极短 deadline → 真实 TIMED_OUT
    near = TaskEnvelope(
        job_id="s-timeout-2",
        attempt_id="a-timeout",
        idempotency_key="k-timeout-2",
        deadline=utc_now() + timedelta(milliseconds=60),
        project_scope="proj-synth",
        payload="slow",
    )
    ack2 = transport.submit(near)
    time.sleep(0.2)
    status = transport.status(near.job_id)
    state = status.state
    timed_out_ok = state is JobState.TIMED_OUT
    return ScenarioOutcome(
        "timeout",
        name,
        (ack.accepted is False)
        and ack2.accepted
        and timed_out_ok,
        {
            "overdue_accepted": ack.accepted,
            "overdue_reason": ack.reason,
            "running_deadline_accepted": ack2.accepted,
            "running_final_state": state.value,
            "running_detail": status.detail,
        },
        note="提交前过期拒收；运行中越过截止 → TIMED_OUT 并回收子进程",
    )


def _run_cancel(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    task = make_task(
        job_id="s-cancel", attempt_id="a-cancel", idempotency_key="k-cancel", payload="slow"
    )
    transport.submit(task)
    before = transport.status(task.job_id).state
    after = transport.cancel(task.job_id)
    result = transport.result(task.job_id)
    return ScenarioOutcome(
        "cancel",
        name,
        before is JobState.RUNNING and after.state is JobState.CANCELLED,
        {
            "state_before": before.value,
            "state_after": after.state.value,
            "result_state": result.state.value,
            "result_known": result.known,
        },
    )


def _run_duplicate_submit(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    # 同幂等键 + 同身份 → duplicate，不新建；exec_count 不增加。
    first = make_task(job_id="s-dup-1", attempt_id="a-dup", idempotency_key="k-dup")
    ack1 = transport.submit(first)
    # 首次提交后采样：第二次同身份提交不应改变 exec_count。
    before = getattr(transport, "exec_count", None)
    ack2 = transport.submit(first)
    after = getattr(transport, "exec_count", None)
    return ScenarioOutcome(
        "duplicate_submit",
        name,
        ack1.duplicate is False and ack2.duplicate is True and ack2.job_id == ack1.job_id,
        {
            "first_duplicate": ack1.duplicate,
            "second_duplicate": ack2.duplicate,
            "second_job_id": ack2.job_id,
            "first_job_id": ack1.job_id,
            "exec_count_before": before,
            "exec_count_after": after,
            "no_reexecution": (before == after) if after is not None else None,
        },
        note="同键同身份第二次提交返回同一条记录、不新建、不重执行",
    )


def _run_identity_conflict(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    """同幂等键但身份不同（job_id/payload 不同）→ 必须拒绝。"""
    first = make_task(job_id="s-id-1", attempt_id="a-id", idempotency_key="k-id")
    conflict = make_task(
        job_id="s-id-2", attempt_id="a-id2", idempotency_key="k-id", payload="ok"
    )
    ack1 = transport.submit(first)
    rejected = False
    try:
        transport.submit(conflict)
    except TransportError:
        rejected = True
    return ScenarioOutcome(
        "identity_conflict",
        name,
        ack1.accepted and rejected,
        {
            "first_accepted": ack1.accepted,
            "conflict_rejected": rejected,
        },
        note="相同幂等键但项目/任务/载荷不同必须拒绝",
    )


def _run_late_result(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    task = make_task(
        job_id="s-late", attempt_id="a-late", idempotency_key="k-late", payload="late"
    )
    transport.submit(task)
    before = transport.status(task.job_id).state
    if name == "http-stub":
        after_state = _inject_late(transport, task.job_id, ok=True)
        known_after = transport.result(task.job_id).known
    else:
        state, _ = _tick_until_settled(transport, task.job_id)
        after_state = state
        known_after = transport.result(task.job_id).known
    return ScenarioOutcome(
        "late_result",
        name,
        before is JobState.RUNNING and after_state is JobState.SUCCEEDED,
        {
            "state_before": before.value,
            "state_after": after_state.value,
            "result_known_after": known_after,
        },
        note="迟到结果仍可被回收；但结果未知期间不得自动重派",
    )


def _run_late_after_cancel(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    """取消后的迟到结果：终态不可变，不得被改写成 SUCCEEDED/FAILED。"""
    task = make_task(
        job_id="s-lc", attempt_id="a-lc", idempotency_key="k-lc", payload="late"
    )
    transport.submit(task)
    transport.cancel(task.job_id)
    before = transport.status(task.job_id).state
    if name == "http-stub":
        after = _inject_late(transport, task.job_id, ok=True)
    else:
        time.sleep(0.2)
        after = transport.status(task.job_id).state
    return ScenarioOutcome(
        "late_after_cancel",
        name,
        before is JobState.CANCELLED and after is JobState.CANCELLED,
        {"state_after_cancel": before.value, "state_after_late": after.value},
        note="取消是终态，迟到结果不得改写",
    )


def _run_late_after_fail(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    """失败后的迟到结果：终态不可变。"""
    task = make_task(
        job_id="s-lf", attempt_id="a-lf", idempotency_key="k-lf", payload="fail"
    )
    transport.submit(task)
    state, _ = _tick_until_settled(transport, task.job_id)
    if name == "http-stub":
        after = _inject_late(transport, task.job_id, ok=True)
    else:
        after = transport.status(task.job_id).state
    return ScenarioOutcome(
        "late_after_fail",
        name,
        state is JobState.FAILED and after is JobState.FAILED,
        {"state_after_fail": state.value, "state_after_late": after.value},
        note="失败是终态，迟到结果不得改写",
    )


def _run_late_after_timeout(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    """超时后的迟到结果：终态不可变。"""
    task = make_task(
        job_id="s-lt", attempt_id="a-lt", idempotency_key="k-lt", payload="slow"
    )
    task = TaskEnvelope(
        job_id=task.job_id,
        attempt_id=task.attempt_id,
        idempotency_key=task.idempotency_key,
        deadline=utc_now() + timedelta(milliseconds=30),
        project_scope=task.project_scope,
        payload=task.payload,
    )
    transport.submit(task)
    time.sleep(0.3)
    state = transport.status(task.job_id).state
    if name == "http-stub":
        # 先让它超时（_maybe_timeout 在 status 里触发），再注入迟到结果
        transport.status(task.job_id)
        after = _inject_late(transport, task.job_id, ok=True)
    else:
        after = transport.status(task.job_id).state
    return ScenarioOutcome(
        "late_after_timeout",
        name,
        state is JobState.TIMED_OUT and after is JobState.TIMED_OUT,
        {"state_after_timeout": state.value, "state_after_late": after.value},
        note="超时是终态，迟到结果不得改写",
    )


def _run_overwrite_unknown(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    """同一 job_id 不得通过新键覆盖已有 UNKNOWN 历史（除合法新 attempt 外）。"""
    task = make_task(
        job_id="s-ow", attempt_id="a-ow", idempotency_key="k-ow", payload="hang"
    )
    ack1 = transport.submit(task)
    assert ack1.state is JobState.UNKNOWN
    # 同 job_id + 新幂等键 + attempt_no 不递增 → 必须拒绝
    overwrite = TaskEnvelope(
        job_id="s-ow",
        attempt_id="a-ow2",
        idempotency_key="k-ow-new",
        deadline=utc_now() + timedelta(seconds=60),
        project_scope="proj-synth",
        attempt_no=1,
        payload="ok",
    )
    rejected = False
    try:
        transport.submit(overwrite)
    except TransportError:
        rejected = True
    # 合法的新 attempt（attempt_no 递增 + 新幂等键）才允许
    retry = TaskEnvelope(
        job_id="s-ow",
        attempt_id="a-ow3",
        idempotency_key="k-ow-retry",
        deadline=utc_now() + timedelta(seconds=60),
        project_scope="proj-synth",
        attempt_no=2,
        payload="ok",
    )
    ack2 = transport.submit(retry)
    return ScenarioOutcome(
        "overwrite_unknown",
        name,
        rejected and ack2.accepted,
        {
            "first_state": ack1.state.value,
            "overwrite_rejected": rejected,
            "legal_attempt_accepted": ack2.accepted,
        },
        note="UNKNOWN 不可被同 attempt 新键覆盖；合法新 attempt 才能显式重派",
    )


_RUNNERS = {
    "startup": _run_startup,
    "output": _run_output,
    "progress": _run_progress,
    "lost_contact": _run_lost_contact,
    "timeout": _run_timeout,
    "cancel": _run_cancel,
    "duplicate_submit": _run_duplicate_submit,
    "identity_conflict": _run_identity_conflict,
    "late_result": _run_late_result,
    "late_after_cancel": _run_late_after_cancel,
    "late_after_fail": _run_late_after_fail,
    "late_after_timeout": _run_late_after_timeout,
    "overwrite_unknown": _run_overwrite_unknown,
}


def run_all() -> list[ScenarioOutcome]:
    """在两个替身上跑完整对比矩阵。"""
    outcomes: list[ScenarioOutcome] = []
    # HTTP 侧使用真实 loopback HTTP 客户端，测量 submit/status/cancel/result 全走 HTTP。
    stub = LocalHttpStubTransport()
    stub.start()
    clients: list[tuple[str, ExecutorTransport, Any]] = [
        ("http-stub", HttpClientTransport(stub), stub),
        ("child-stub", FixedChildProcessTransport(), None),
    ]
    for name, transport, extra in clients:
        try:
            for scenario in SCENARIOS:
                runner = _RUNNERS[scenario]
                try:
                    outcomes.append(runner(transport, name))
                except TransportError as exc:
                    outcomes.append(
                        ScenarioOutcome(scenario, name, False, {}, note=f"transport error: {exc}")
                    )
        finally:
            transport.close()
            if extra is not None:
                extra.close()
    return outcomes


def render_matrix(outcomes: list[ScenarioOutcome]) -> str:
    """把对比结果渲染成 Markdown 表格。"""
    lines = [
        "# EXP-09 · Agent-Link 与 CLI 调度对比矩阵（模拟）",
        "",
        "| 场景 | HTTP 替身 | 子进程替身 | 说明 |",
        "| --- | --- | --- | --- |",
    ]
    by_scenario: dict[str, dict[str, ScenarioOutcome]] = {}
    for outcome in outcomes:
        by_scenario.setdefault(outcome.scenario, {})[outcome.transport] = outcome
    for scenario in SCENARIOS:
        row = by_scenario.get(scenario, {})
        http = row.get("http-stub")
        child = row.get("child-stub")
        http_text = _cell(http)
        child_text = _cell(child)
        note = (http.note if http else "") or (child.note if child else "")
        lines.append(f"| {scenario} | {http_text} | {child_text} | {note} |")
    lines.append("")
    return "\n".join(lines)


def _cell(outcome: ScenarioOutcome | None) -> str:
    if outcome is None:
        return "缺"
    mark = "通过" if outcome.ok else "未通过"
    return f"{mark} {json_safe(outcome.observed)}"


def json_safe(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def outcomes_to_dict(outcomes: list[ScenarioOutcome]) -> list[dict[str, Any]]:
    return [asdict(outcome) for outcome in outcomes]
