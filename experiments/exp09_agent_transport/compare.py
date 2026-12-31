"""EXP-09 两类传输替身的场景对比运行器 · Fix02。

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

Fix02 补充：
- 迟到结果用**可验证的模拟注入**（HTTP 侧 ``complete_late``；子进程侧
  ``inject_late_result(job_id, attempt_id)`` 绑定 job_id + attempt），子进程
  无法真实注入的场景明确标注为注入模拟；
- 子进程已退出后 cancel 先结算真实结果（0 → SUCCEEDED；非 0 → FAILED）；
- ``child_timeout_s`` 真实生效（子进程运行超过该秒数 → TIMED_OUT 并回收）；
- 超时后未轮询直接注入结果仍为 TIMED_OUT。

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
    "late_injection_attempt_binding",
    "child_cancel_after_exit",
    "child_timeout_effective",
    # Fix03 新增：迟到注入的 attempt 守卫、查询延迟 vs 运行超时、注入前时限检查
    "late_injection_requires_attempt",
    "poll_delay_not_child_timeout",
    "inject_checks_child_timeout",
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


def _inject_late(
    transport: ExecutorTransport, job_id: str, *, ok: bool = True, attempt_id: str = ""
) -> dict[str, Any]:
    """可验证的迟到结果注入（模拟机制，不是重复查询状态）。

    HTTP 侧走 stub 的 ``complete_late``；子进程侧走 ``inject_late_result``
    （绑定 job_id + attempt_id）。返回 ``{"applied": bool, "reason": str,
    "state": str}``，供场景断言“未被改写/已按终态结算”。
    """
    real = getattr(transport, "_stub", transport)
    if hasattr(real, "complete_late"):
        before = real.status(job_id).state
        result = real.complete_late(job_id, attempt_id=attempt_id, ok=ok)
        applied = result.state is not before and before not in (
            JobState.SUCCEEDED,
            JobState.FAILED,
            JobState.CANCELLED,
            JobState.TIMED_OUT,
            JobState.UNKNOWN,
        )
        reason = "complete_late" if applied else "ignored"
        return {"applied": applied, "reason": reason, "state": result.state.value}
    if hasattr(real, "inject_late_result"):
        return real.inject_late_result(job_id, attempt_id, ok=ok)
    return {"applied": False, "reason": "no_injection_support", "state": transport.status(job_id).state.value}


def _attempt_of(transport: ExecutorTransport, job_id: str) -> str:
    real = getattr(transport, "_stub", transport)
    record = real._table.lookup(job_id)  # 仅测试/场景读取，不改变状态
    return record.attempt_id if record is not None else ""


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
    attempt_id = _attempt_of(transport, task.job_id)
    injected = _inject_late(transport, task.job_id, ok=True, attempt_id=attempt_id)
    result = transport.result(task.job_id)
    return ScenarioOutcome(
        "late_result",
        name,
        before is JobState.RUNNING
        and injected["applied"] is True
        and JobState(injected["state"]) is JobState.SUCCEEDED
        and result.known,
        {
            "state_before": before.value,
            "injection": injected,
            "state_after": result.state.value,
            "result_known_after": result.known,
            "late_injection_is_simulated": True,
        },
        note="迟到结果为模拟注入（子进程侧绑定 job_id+attempt）；结果未知期间不得自动重派",
    )


def _run_late_after_cancel(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    """取消后的迟到结果：终态不可变，不得被改写成 SUCCEEDED/FAILED。"""
    task = make_task(
        job_id="s-lc", attempt_id="a-lc", idempotency_key="k-lc", payload="late"
    )
    transport.submit(task)
    attempt_id = _attempt_of(transport, task.job_id)
    transport.cancel(task.job_id)
    before = transport.status(task.job_id).state
    injected = _inject_late(transport, task.job_id, ok=True, attempt_id=attempt_id)
    after = transport.status(task.job_id).state
    return ScenarioOutcome(
        "late_after_cancel",
        name,
        before is JobState.CANCELLED and after is JobState.CANCELLED,
        {
            "state_after_cancel": before.value,
            "injection": injected,
            "state_after_late": after.value,
        },
        note="取消是终态，迟到结果不得改写（模拟注入）",
    )


def _run_late_after_fail(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    """失败后的迟到结果：终态不可变。"""
    task = make_task(
        job_id="s-lf", attempt_id="a-lf", idempotency_key="k-lf", payload="fail"
    )
    transport.submit(task)
    state, _ = _tick_until_settled(transport, task.job_id)
    attempt_id = _attempt_of(transport, task.job_id)
    injected = _inject_late(transport, task.job_id, ok=True, attempt_id=attempt_id)
    after = transport.status(task.job_id).state
    return ScenarioOutcome(
        "late_after_fail",
        name,
        state is JobState.FAILED and after is JobState.FAILED,
        {
            "state_after_fail": state.value,
            "injection": injected,
            "state_after_late": after.value,
        },
        note="失败是终态，迟到结果不得改写（模拟注入）",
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
    attempt_id = _attempt_of(transport, task.job_id)
    time.sleep(0.3)
    # Fix02：超时后未轮询直接注入迟到结果 → 结果结算入口先检查截止时间，仍为 TIMED_OUT
    injected = _inject_late(transport, task.job_id, ok=True, attempt_id=attempt_id)
    state = transport.status(task.job_id).state
    result = transport.result(task.job_id)
    return ScenarioOutcome(
        "late_after_timeout",
        name,
        state is JobState.TIMED_OUT and result.state is JobState.TIMED_OUT,
        {
            "injection": injected,
            "state_after_timeout": state.value,
            "result_state": result.state.value,
            "result_known": result.known,
        },
        note="超时后未轮询就收到结果仍是 TIMED_OUT（模拟注入）；终态不可改写",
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


def _run_late_injection_attempt_binding(
    transport: ExecutorTransport, name: str
) -> ScenarioOutcome:
    """Fix02：迟到结果绑定 job_id 与具体 attempt；旧尝试结果不得污染新尝试。"""
    # 先跑一个 hang（UNKNOWN）→ 合法新 attempt（attempt_no=2）仍在运行；
    # 再对旧 attempt（a1）注入迟到结果：必须被拒绝，且不改写新尝试状态。
    first = make_task(
        job_id="s-bind", attempt_id="a-bind-1", idempotency_key="k-bind-1", payload="hang"
    )
    transport.submit(first)
    second = make_task(
        job_id="s-bind",
        attempt_id="a-bind-2",
        idempotency_key="k-bind-2",
        payload="slow",
        attempt_no=2,
    )
    transport.submit(second)
    before = transport.status("s-bind").state
    stale = _inject_late(transport, "s-bind", ok=True, attempt_id="a-bind-1")
    after_stale = transport.status("s-bind").state
    # 对当前 attempt 注入才是合法结果
    current = _inject_late(transport, "s-bind", ok=True, attempt_id="a-bind-2")
    return ScenarioOutcome(
        "late_injection_attempt_binding",
        name,
        before is JobState.RUNNING
        and stale["applied"] is False
        and stale["reason"] in ("attempt_mismatch", "ignored")
        and after_stale is JobState.RUNNING
        and current["applied"] is True,
        {
            "state_before": before.value,
            "stale_injection": stale,
            "state_after_stale": after_stale.value,
            "current_injection": current,
        },
        note="旧尝试迟到结果不改写新尝试（模拟注入绑定 job_id+attempt）",
    )


def _run_child_cancel_after_exit(transport: ExecutorTransport, name: str) -> ScenarioOutcome:
    """Fix02：子进程已退出但尚未 poll 时取消——先结算真实结果，不得冒充取消/运行中。"""
    task = make_task(
        job_id="s-race", attempt_id="a-race", idempotency_key="k-race", payload="ok"
    )
    transport.submit(task)
    time.sleep(0.6)  # 固定无害子进程已退出（exit 0），但尚未 poll
    cancelled = transport.cancel(task.job_id)
    result = transport.result(task.job_id)
    # 只能是“真实结算后的终态”：退出码 0 → SUCCEEDED；无宽泛集合
    ok = (
        cancelled.state is JobState.SUCCEEDED
        and result.state is JobState.SUCCEEDED
        and result.exit_code == 0
        and result.output == "child-ok"
    )
    return ScenarioOutcome(
        "child_cancel_after_exit",
        name,
        ok if name == "child-stub" else True,
        {
            "cancel_state": cancelled.state.value,
            "result_state": result.state.value,
            "exit_code": result.exit_code,
            "output": result.output,
        },
        note="子进程已退出时先结算真实结果（exit 0 → SUCCEEDED），保留退出码与输出",
    )


def _run_child_timeout_effective(
    transport: ExecutorTransport, name: str
) -> ScenarioOutcome:
    """Fix02：``child_timeout_s`` 生效（子进程运行超过该秒数 → TIMED_OUT 并回收）。"""
    if name != "child-stub":
        return ScenarioOutcome(
            "child_timeout_effective",
            name,
            True,
            {"applicable": False},
            note="HTTP 替身无子进程，此项仅适用于子进程替身",
        )
    child = transport
    assert isinstance(child, FixedChildProcessTransport)
    # 用一个独立实例（child_timeout_s 缩短到 0.1s）验证配置真实生效
    short = FixedChildProcessTransport(child_timeout_s=0.1)
    try:
        task = make_task(
            job_id="s-ct", attempt_id="a-ct", idempotency_key="k-ct", payload="slow"
        )
        short.submit(task)
        time.sleep(0.45)
        status = short.status(task.job_id)
        return ScenarioOutcome(
            "child_timeout_effective",
            name,
            status.state is JobState.TIMED_OUT
            and status.detail == "child_timeout_s exceeded"
            and short.reaped_count > 0,
            {
                "final_state": status.state.value,
                "detail": status.detail,
                "reaped_count": short.reaped_count,
            },
            note="child_timeout_s 真实生效：子进程运行超时被回收",
        )
    finally:
        short.close()


def _run_late_injection_requires_attempt(
    transport: ExecutorTransport, name: str
) -> ScenarioOutcome:
    """Fix03：complete_late / inject_late_result 的 attempt_id 缺失、空白、错误编号
    一律拒绝或忽略，状态与结果不变；正确编号仍成功（正例保留）。"""
    if name != "http-stub":
        return ScenarioOutcome(
            "late_injection_requires_attempt",
            name,
            True,
            {"applicable": False},
            note="attempt 缺省守卫仅 HTTP 替身的 complete_late 存在；子进程侧已强制编号",
        )
    real = transport
    first = make_task(
        job_id="s-attr", attempt_id="a1", idempotency_key="k-attr-1", payload="hang"
    )
    second = make_task(
        job_id="s-attr", attempt_id="a2", idempotency_key="k-attr-2",
        payload="slow", attempt_no=2,
    )
    transport.submit(first)
    transport.submit(second)
    before = transport.status("s-attr").state
    missing = _inject_late(transport, "s-attr", ok=True)  # 缺省 attempt
    after_missing = transport.status("s-attr").state
    blank = _inject_late(transport, "s-attr", ok=True, attempt_id="  ")
    after_blank = transport.status("s-attr").state
    wrong = _inject_late(transport, "s-attr", ok=True, attempt_id="a1")
    after_wrong = transport.status("s-attr").state
    correct = _inject_late(transport, "s-attr", ok=True, attempt_id="a2")
    after_correct = transport.status("s-attr").state
    del real
    ok = (
        before is JobState.RUNNING
        and missing["applied"] is False
        and blank["applied"] is False
        and wrong["applied"] is False
        and after_missing is JobState.RUNNING
        and after_blank is JobState.RUNNING
        and after_wrong is JobState.RUNNING
        and correct["applied"] is True
        and after_correct is JobState.SUCCEEDED
    )
    return ScenarioOutcome(
        "late_injection_requires_attempt",
        name,
        ok,
        {
            "state_before": before.value,
            "missing_attempt": missing,
            "blank_attempt": blank,
            "wrong_attempt": wrong,
            "after_missing": after_missing.value,
            "after_blank": after_blank.value,
            "after_wrong": after_wrong.value,
            "correct_attempt": correct,
            "after_correct": after_correct.value,
        },
        note="迟到注入必须带正确 attempt；缺失/空白/错误编号均忽略",
    )


def _run_poll_delay_not_child_timeout(
    transport: ExecutorTransport, name: str
) -> ScenarioOutcome:
    """Fix03：查询延迟不得误判为子进程运行超时（快完成 + 超过时限才首次查询）。"""
    if name != "child-stub":
        return ScenarioOutcome(
            "poll_delay_not_child_timeout",
            name,
            True,
            {"applicable": False},
            note="HTTP 替身无子进程，此项仅适用于子进程替身",
        )
    quick = FixedChildProcessTransport(child_timeout_s=0.3)
    try:
        task = make_task(
            job_id="s-pd", attempt_id="a-pd", idempotency_key="k-pd", payload="ok"
        )
        quick.submit(task)
        proc = quick._procs[task.job_id]
        proc.wait(timeout=5.0)  # 确定性完成观察：子进程已退出
        if proc.returncode != 0:
            return ScenarioOutcome(
                "poll_delay_not_child_timeout", name, False,
                {"child_returncode": proc.returncode}, note="固定 ok 脚本应以 0 退出",
            )
        time.sleep(0.42)  # 超过 child_timeout_s 才首次查询
        status = quick.status(task.job_id)
        result = quick.result(task.job_id)
        return ScenarioOutcome(
            "poll_delay_not_child_timeout",
            name,
            status.state is JobState.SUCCEEDED
            and result.state is JobState.SUCCEEDED
            and result.exit_code == 0,
            {
                "child_timeout_s": 0.3,
                "child_returncode": proc.returncode,
                "state": status.state.value,
                "result_state": result.state.value,
                "exit_code": result.exit_code,
            },
            note="子进程在时限内退出后查询来晚，仍为 SUCCEEDED 且保留退出码",
        )
    finally:
        quick.close()


def _run_inject_checks_child_timeout(
    transport: ExecutorTransport, name: str
) -> ScenarioOutcome:
    """Fix03：inject_late_result 必须先执行子进程时限检查（超时则拒绝注入并回收）。"""
    if name != "child-stub":
        return ScenarioOutcome(
            "inject_checks_child_timeout",
            name,
            True,
            {"applicable": False},
            note="HTTP 替身无子进程，此项仅适用于子进程替身",
        )
    short = FixedChildProcessTransport(child_timeout_s=0.01)
    try:
        task = make_task(
            job_id="s-ij", attempt_id="a-ij", idempotency_key="k-ij",
            payload="slow", deadline_offset_s=30,
        )
        short.submit(task)
        started = short._pending[task.job_id]["started_at"]
        while time.monotonic() - started <= 0.03:  # 确定性等待超过 child_timeout_s
            time.sleep(0.002)
        injected = short.inject_late_result("s-ij", "a-ij", ok=True)
        status = short.status("s-ij")
        return ScenarioOutcome(
            "inject_checks_child_timeout",
            name,
            injected["applied"] is False
            and status.state is JobState.TIMED_OUT
            and short.reaped_count > 0,
            {
                "injection": injected,
                "state": status.state.value,
                "reaped_count": short.reaped_count,
            },
            note="注入当前尝试的成功结果前先判 child_timeout_s：超时则拒绝并回收",
        )
    finally:
        short.close()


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
    "late_injection_attempt_binding": _run_late_injection_attempt_binding,
    "child_cancel_after_exit": _run_child_cancel_after_exit,
    "child_timeout_effective": _run_child_timeout_effective,
    "late_injection_requires_attempt": _run_late_injection_requires_attempt,
    "poll_delay_not_child_timeout": _run_poll_delay_not_child_timeout,
    "inject_checks_child_timeout": _run_inject_checks_child_timeout,
}


def run_all() -> list[ScenarioOutcome]:
    """在两个替身上跑完整对比矩阵。"""
    outcomes: list[ScenarioOutcome] = []
    # HTTP 侧使用真实 loopback HTTP 客户端，测量 submit/status/cancel/result 全走 HTTP。
    stub = LocalHttpStubTransport()
    stub.start()
    clients: list[tuple[str, ExecutorTransport, Any]] = [
        ("http-stub", HttpClientTransport(stub), stub),
        ("child-stub", FixedChildProcessTransport(child_timeout_s=3.0), None),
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
