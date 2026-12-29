"""EXP-09 两类传输替身的场景对比运行器。

用同一批合成任务（合成 job/attempt/幂等键/截止时间）分别跑
``LocalHttpStubTransport`` 与 ``FixedChildProcessTransport``，记录：

- 启动耗时（submit 往返 / 进程启动开销，实测，单位毫秒）
- 输出回收（能否拿到 stdout/结果，以及拿到什么）
- 进度（是否可观察 running 之外的进度）
- 失联（hang 行为：状态是否变 UNKNOWN、结果是否 known=False）
- 超时（deadline 已过 submit 是否被拒；子进程超时行为）
- 取消（cancel 后状态；失联时取消是否无法确认）
- 重复提交（同幂等键第二次 submit 是否 duplicate=True 且不新建）
- 迟到结果（late 行为：先 running，后 complete_late 到达）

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
    LocalHttpStubTransport,
    make_task,
)

SCENARIOS = ("startup", "output", "progress", "lost_contact", "timeout", "cancel",
             "duplicate_submit", "late_result")


@dataclass
class ScenarioOutcome:
    scenario: str
    transport: str
    ok: bool
    observed: dict[str, Any] = field(default_factory=dict)
    note: str = ""


def _ms(start: float, end: float) -> float:
    return round((end - start) * 1000.0, 3)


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
    task = make_task(job_id="s-start", attempt_id="a-start", idempotency_key="k-start")
    t0 = time.perf_counter()
    ack = transport.submit(task)
    submit_ms = _ms(t0, time.perf_counter())
    state, settle_ms = _tick_until_settled(transport, task.job_id)
    return ScenarioOutcome(
        "startup",
        name,
        ack.accepted and state == JobState.SUCCEEDED,
        {
            "submit_ms": submit_ms,
            "settle_ms": settle_ms,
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
    ack = transport.submit(task)
    status = transport.status(task.job_id)
    result = transport.result(task.job_id)
    cancelled = transport.cancel(task.job_id)
    result_after_cancel = transport.result(task.job_id)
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
            "dispatch_retry_allowed": False,
        },
        note="结果未知时禁止自动重派；取消后仍无法确认外部已停",
    )


def _run_timeout(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    # 1) 截止时间已过 → submit 直接拒收
    overdue = TaskEnvelope(
        job_id="s-timeout-1",
        attempt_id="a-timeout",
        idempotency_key="k-timeout-1",
        deadline=utc_now() - timedelta(seconds=1),
        project_scope="proj-synth",
        payload="ok",
    )
    ack = transport.submit(overdue)
    # 2) slow 行为 + 短截止时间：不超时则正常完成；这里检查"有截止时间仍被受理"
    near = make_task(
        job_id="s-timeout-2",
        attempt_id="a-timeout",
        idempotency_key="k-timeout-2",
        payload="ok",
        deadline_offset_s=60,
    )
    ack2 = transport.submit(near)
    state, _ = _tick_until_settled(transport, near.job_id)
    return ScenarioOutcome(
        "timeout",
        name,
        (ack.accepted is False) and ack2.accepted and state is JobState.SUCCEEDED,
        {
            "overdue_accepted": ack.accepted,
            "overdue_reason": ack.reason,
            "near_deadline_accepted": ack2.accepted,
            "near_final_state": state.value,
        },
        note="截止时间过期在 submit 时拒绝；替身内未模拟运行中强制超时",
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
    first = make_task(job_id="s-dup-1", attempt_id="a-dup", idempotency_key="k-dup")
    second = make_task(job_id="s-dup-2", attempt_id="a-dup2", idempotency_key="k-dup")
    ack1 = transport.submit(first)
    ack2 = transport.submit(second)
    return ScenarioOutcome(
        "duplicate_submit",
        name,
        ack1.duplicate is False and ack2.duplicate is True and ack2.job_id == ack1.job_id,
        {
            "first_duplicate": ack1.duplicate,
            "second_duplicate": ack2.duplicate,
            "second_job_id": ack2.job_id,
            "first_job_id": ack1.job_id,
        },
        note="同幂等键第二次提交返回同一条记录，不新建 job",
    )


def _run_late_result(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    task = make_task(
        job_id="s-late", attempt_id="a-late", idempotency_key="k-late", payload="late"
    )
    transport.submit(task)
    before = transport.status(task.job_id).state
    if name == "http-stub":
        late = transport.complete_late(task.job_id, ok=True)  # type: ignore[attr-defined]
        after_state = late.state
        known_after = late.known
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


_RUNNERS = {
    "startup": _run_startup,
    "output": _run_output,
    "progress": _run_progress,
    "lost_contact": _run_lost_contact,
    "timeout": _run_timeout,
    "cancel": _run_cancel,
    "duplicate_submit": _run_duplicate_submit,
    "late_result": _run_late_result,
}


def run_all() -> list[ScenarioOutcome]:
    """在两个替身上跑完整对比矩阵。"""
    outcomes: list[ScenarioOutcome] = []
    for name, factory in (
        ("http-stub", LocalHttpStubTransport),
        ("child-stub", FixedChildProcessTransport),
    ):
        transport = factory()
        try:
            if isinstance(transport, LocalHttpStubTransport):
                transport.start()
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
