"""EXP-09 验收测试：统一 submit/status/cancel/result 协议 + 两个模拟执行器。

仅标准库；本地回环；无真实 Agent / 凭据 / 工作目录访问。
"""

from __future__ import annotations

import copy
import json
import tempfile
import time
import unittest
import urllib.request
from datetime import timedelta
from pathlib import Path

from experiments.exp09_agent_transport import compare, protocol
from experiments.exp09_agent_transport.protocol import (
    Ack,
    JobState,
    JobStatus,
    TaskEnvelope,
    TransportError,
    utc_now,
)
from experiments.exp09_agent_transport.transports import (
    FixedChildProcessTransport,
    LocalHttpStubTransport,
    make_task,
)

UTC = None


class ProtocolValidationTests(unittest.TestCase):
    def test_valid_task_roundtrip(self) -> None:
        task = make_task(job_id="j-1", attempt_id="a-1", idempotency_key="k-1")
        again = TaskEnvelope.from_dict(task.to_dict())
        self.assertEqual(again, task)

    def test_missing_field_rejected(self) -> None:
        with self.assertRaises(TransportError):
            TaskEnvelope.from_dict({"job_id": "j"})

    def test_whitespace_id_rejected(self) -> None:
        with self.assertRaises(TransportError):
            make_task(job_id="bad id", attempt_id="a", idempotency_key="k")

    def test_naive_deadline_rejected(self) -> None:
        raw = make_task(job_id="j", attempt_id="a", idempotency_key="k").to_dict()
        raw["deadline"] = "2030-01-01T00:00:00"
        with self.assertRaises(TransportError):
            TaskEnvelope.from_dict(raw)

    def test_non_utc_deadline_rejected(self) -> None:
        from datetime import datetime, timezone

        shanghai = datetime(2030, 1, 1, tzinfo=timezone(timedelta(hours=8)))
        with self.assertRaises(TransportError):
            TaskEnvelope(
                job_id="j",
                attempt_id="a",
                idempotency_key="k",
                deadline=shanghai,
                project_scope="proj",
            )


class _TransportContractMixin:
    """两个替身共用的协议契约断言（子类提供 make_transport()）。"""

    def make_transport(self):  # pragma: no cover - override
        raise NotImplementedError

    def test_submit_status_result(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(job_id="c-1", attempt_id="a-1", idempotency_key="ck-1")
            ack = transport.submit(task)
            self.assertIsInstance(ack, Ack)
            self.assertTrue(ack.accepted)
            self.assertFalse(ack.duplicate)
            status = transport.status(task.job_id)
            self.assertIsInstance(status, JobStatus)
            self.assertEqual(status.job_id, task.job_id)
            self.assertEqual(status.idempotency_key, task.idempotency_key)
        finally:
            transport.close()

    def test_idempotency(self) -> None:
        transport = self.make_transport()
        try:
            first = make_task(job_id="i-1", attempt_id="a", idempotency_key="ik-1")
            # 同幂等键 + 同身份（同 job/attempt/项目/载荷/截止时间）的重试 → duplicate
            second = copy.deepcopy(first)
            ack1 = transport.submit(first)
            ack2 = transport.submit(second)
            self.assertFalse(ack1.duplicate)
            self.assertTrue(ack2.duplicate)
            self.assertEqual(ack1.job_id, ack2.job_id)
        finally:
            transport.close()

    def test_idempotency_same_key_different_job_rejected(self) -> None:
        """Fix01：同幂等键但 job_id 的不同任务必须拒绝，不得冒充 duplicate。"""
        transport = self.make_transport()
        try:
            first = make_task(job_id="id-1", attempt_id="a", idempotency_key="idk-1")
            conflicting = make_task(
                job_id="id-2", attempt_id="a2", idempotency_key="idk-1"
            )
            transport.submit(first)
            with self.assertRaises(TransportError):
                transport.submit(conflicting)
            # 原记录未被新建/覆盖
            self.assertEqual(transport.status("id-1").idempotency_key, "idk-1")
            with self.assertRaises(TransportError):
                transport.status("id-2")
        finally:
            transport.close()

    def test_idempotency_same_key_different_payload_rejected(self) -> None:
        transport = self.make_transport()
        try:
            first = make_task(
                job_id="ip-1", attempt_id="a", idempotency_key="ipk-1", payload="ok"
            )
            conflicting = make_task(
                job_id="ip-1", attempt_id="a", idempotency_key="ipk-1", payload="fail"
            )
            transport.submit(first)
            with self.assertRaises(TransportError):
                transport.submit(conflicting)
        finally:
            transport.close()

    def test_same_job_id_new_key_cannot_overwrite_unknown(self) -> None:
        """Fix01：同一 job_id 不得通过新键覆盖已有 UNKNOWN 历史。"""
        transport = self.make_transport()
        try:
            hang = make_task(
                job_id="ow-1", attempt_id="a", idempotency_key="owk-1", payload="hang"
            )
            ack = transport.submit(hang)
            self.assertIs(ack.state, JobState.UNKNOWN)
            overwrite = make_task(
                job_id="ow-1", attempt_id="a2", idempotency_key="owk-new", payload="ok"
            )
            with self.assertRaises(TransportError):
                transport.submit(overwrite)
            self.assertIs(transport.status("ow-1").state, JobState.UNKNOWN)
        finally:
            transport.close()

    def test_same_job_id_legal_new_attempt(self) -> None:
        """Fix01：前次尝试到终态/UNKNOWN 后，新幂等键 + attempt_no 递增才允许。"""
        transport = self.make_transport()
        try:
            first = make_task(
                job_id="at-1", attempt_id="a1", idempotency_key="atk-1", payload="hang"
            )
            transport.submit(first)
            retry = make_task(
                job_id="at-1",
                attempt_id="a2",
                idempotency_key="atk-2",
                payload="ok",
                attempt_no=2,
            )
            ack = transport.submit(retry)
            self.assertTrue(ack.accepted)
            self.assertFalse(ack.duplicate)
            # 不允许对仍在终态的同类任务重复同一 attempt_no
            same_attempt = make_task(
                job_id="at-1",
                attempt_id="a3",
                idempotency_key="atk-3",
                payload="ok",
                attempt_no=1,
            )
            with self.assertRaises(TransportError):
                transport.submit(same_attempt)
        finally:
            transport.close()

    def test_cannot_overwrite_running_job_with_new_attempt(self) -> None:
        """Fix01：前一次尝试还在运行（非终态/非 UNKNOWN）不得开新 attempt。"""
        transport = self.make_transport()
        try:
            running = make_task(
                job_id="run-1", attempt_id="a1", idempotency_key="rk-1", payload="slow"
            )
            transport.submit(running)
            new_attempt = make_task(
                job_id="run-1",
                attempt_id="a2",
                idempotency_key="rk-2",
                payload="ok",
                attempt_no=2,
            )
            with self.assertRaises(TransportError):
                transport.submit(new_attempt)
            transport.cancel("run-1")
        finally:
            transport.close()

    def test_unknown_job_raises(self) -> None:
        transport = self.make_transport()
        try:
            with self.assertRaises(TransportError):
                transport.status("missing-job")
        finally:
            transport.close()

    def test_deadline_in_past_rejected(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="d-1",
                attempt_id="a",
                idempotency_key="dk-1",
                deadline_offset_s=-5,
            )
            ack = transport.submit(task)
            self.assertFalse(ack.accepted)
            self.assertEqual(ack.reason, "deadline_already_passed")
        finally:
            transport.close()

    def test_lost_contact_unknown_no_auto_retry(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="l-1", attempt_id="a", idempotency_key="lk-1", payload="hang"
            )
            transport.submit(task)
            status = transport.status(task.job_id)
            self.assertIs(status.state, JobState.UNKNOWN)
            result = transport.result(task.job_id)
            self.assertFalse(result.known)
            cancelled = transport.cancel(task.job_id)
            self.assertIs(cancelled.state, JobState.UNKNOWN)
            self.assertFalse(transport.result(task.job_id).known)
        finally:
            transport.close()

    def test_cancel_running(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="x-1", attempt_id="a", idempotency_key="xk-1", payload="slow"
            )
            transport.submit(task)
            self.assertIs(transport.status(task.job_id).state, JobState.RUNNING)
            cancelled = transport.cancel(task.job_id)
            self.assertIs(cancelled.state, JobState.CANCELLED)
        finally:
            transport.close()

    def test_late_result_after_cancel_does_not_overwrite(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="lc-1", attempt_id="a", idempotency_key="lck-1", payload="slow"
            )
            transport.submit(task)
            cancelled = transport.cancel(task.job_id)
            self.assertIs(cancelled.state, JobState.CANCELLED)
            # 子进程侧让子进程自然结束，再读取：终态仍为 CANCELLED
            time.sleep(0.3)
            self.assertIs(transport.status(task.job_id).state, JobState.CANCELLED)
            self.assertIs(transport.result(task.job_id).state, JobState.CANCELLED)
        finally:
            transport.close()

    def test_late_result_after_fail_does_not_overwrite(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="lf-1", attempt_id="a", idempotency_key="lfk-1", payload="fail"
            )
            transport.submit(task)
            state, _ = compare._tick_until_settled(transport, task.job_id)
            self.assertIs(state, JobState.FAILED)
            time.sleep(0.2)
            self.assertIs(transport.status(task.job_id).state, JobState.FAILED)
        finally:
            transport.close()

    def test_runtime_deadline_marks_timed_out(self) -> None:
        """Fix01：运行中越过 deadline → TIMED_OUT（区别于提交前已过期与失联）。"""
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="to-1", attempt_id="a", idempotency_key="tok-1", payload="slow"
            )
            task = TaskEnvelope(
                job_id=task.job_id,
                attempt_id=task.attempt_id,
                idempotency_key=task.idempotency_key,
                deadline=utc_now() + timedelta(milliseconds=40),
                project_scope=task.project_scope,
                payload=task.payload,
            )
            ack = transport.submit(task)
            self.assertTrue(ack.accepted)
            time.sleep(0.25)
            self.assertIs(transport.status(task.job_id).state, JobState.TIMED_OUT)
        finally:
            transport.close()


class HttpStubTests(_TransportContractMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.transport = LocalHttpStubTransport()
        self.url = self.transport.start()

    def tearDown(self) -> None:
        self.transport.close()

    def make_transport(self):
        return LocalHttpStubTransport()

    def test_http_submit_status_roundtrip(self) -> None:
        task = make_task(job_id="h-1", attempt_id="a", idempotency_key="hk-1")
        body = json.dumps(task.to_dict()).encode("utf-8")
        request = urllib.request.Request(
            f"{self.url}/submit", data=body, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(payload["accepted"])
        with urllib.request.urlopen(f"{self.url}/status/{task.job_id}", timeout=5) as response:
            status = json.loads(response.read().decode("utf-8"))
        self.assertEqual(status["state"], "succeeded")

    def test_http_unknown_path_404(self) -> None:
        request = urllib.request.Request(f"{self.url}/nope")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 404)

    def test_http_bad_json_400(self) -> None:
        request = urllib.request.Request(
            f"{self.url}/submit", data=b"{bad", headers={"Content-Type": "application/json"}
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 400)

    def test_late_result_recoverable(self) -> None:
        task = make_task(
            job_id="late-1", attempt_id="a", idempotency_key="late-k", payload="late"
        )
        self.transport.submit(task)
        self.assertIs(self.transport.status(task.job_id).state, JobState.RUNNING)
        result = self.transport.complete_late(task.job_id, attempt_id="a", ok=True)
        self.assertIs(result.state, JobState.SUCCEEDED)
        self.assertTrue(result.known)

    def test_http_client_transport_full_roundtrip(self) -> None:
        """Fix01：HttpClientTransport 的 submit/status/cancel/result 四操作全走真实 HTTP。"""
        from experiments.exp09_agent_transport.transports import HttpClientTransport

        client = HttpClientTransport(self.transport)
        task = make_task(
            job_id="hc-1", attempt_id="a", idempotency_key="hck-1", payload="slow"
        )
        ack = client.submit(task)
        self.assertTrue(ack.accepted)
        self.assertIs(client.status(task.job_id).state, JobState.RUNNING)
        cancelled = client.cancel(task.job_id)
        self.assertIs(cancelled.state, JobState.CANCELLED)
        result = client.result(task.job_id)
        self.assertIs(result.state, JobState.CANCELLED)
        self.assertTrue(result.known)

    def test_http_client_idempotency_and_conflict(self) -> None:
        from experiments.exp09_agent_transport.transports import HttpClientTransport

        client = HttpClientTransport(self.transport)
        task = make_task(job_id="hci-1", attempt_id="a", idempotency_key="hcik-1")
        ack1 = client.submit(task)
        ack2 = client.submit(task)
        self.assertFalse(ack1.duplicate)
        self.assertTrue(ack2.duplicate)
        conflicting = make_task(
            job_id="hci-2", attempt_id="a", idempotency_key="hcik-1"
        )
        from experiments.exp09_agent_transport.protocol import TransportError

        with self.assertRaises(TransportError):
            client.submit(conflicting)

    def test_http_client_status_after_timeout(self) -> None:
        from experiments.exp09_agent_transport.transports import HttpClientTransport

        client = HttpClientTransport(self.transport)
        task = make_task(
            job_id="hct-1", attempt_id="a", idempotency_key="hctk-1", payload="slow"
        )
        task = TaskEnvelope(
            job_id=task.job_id,
            attempt_id=task.attempt_id,
            idempotency_key=task.idempotency_key,
            deadline=utc_now() + timedelta(milliseconds=30),
            project_scope=task.project_scope,
            payload=task.payload,
        )
        client.submit(task)
        time.sleep(0.2)
        self.assertIs(client.status(task.job_id).state, JobState.TIMED_OUT)


class ChildStubTests(_TransportContractMixin, unittest.TestCase):
    def make_transport(self):
        return FixedChildProcessTransport()

    def test_child_output_collected(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(job_id="ch-1", attempt_id="a", idempotency_key="chk-1")
            transport.submit(task)
            state, _ = compare._tick_until_settled(transport, task.job_id)
            self.assertIs(state, JobState.SUCCEEDED)
            result = transport.result(task.job_id)
            self.assertEqual(result.output, "child-ok")
            self.assertEqual(result.exit_code, 0)
        finally:
            transport.close()

    def test_child_failure(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="ch-2", attempt_id="a", idempotency_key="chk-2", payload="fail"
            )
            transport.submit(task)
            state, _ = compare._tick_until_settled(transport, task.job_id)
            self.assertIs(state, JobState.FAILED)
            self.assertEqual(transport.result(task.job_id).exit_code, 1)
        finally:
            transport.close()

    def test_cancel_race_child_exited_before_poll(self) -> None:
        """Fix01：子进程已退出但尚未 poll 时 cancel——不得被当成 running 丢弃结果。"""
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="cr-1", attempt_id="a", idempotency_key="crk-1", payload="ok"
            )
            transport.submit(task)
            time.sleep(0.4)  # 子进程已退出，但尚未 poll
            cancelled = transport.cancel(task.job_id)
            # 已退出的子进程结果已在，取消不把它伪装成成功重跑；状态进入终态
            self.assertIn(cancelled.state, (JobState.CANCELLED, JobState.SUCCEEDED))
            self.assertIsNot(cancelled.state, JobState.RUNNING)
            # 之后 status/result 仍为终态，不会回到运行中
            self.assertIn(
                transport.status(task.job_id).state,
                (JobState.CANCELLED, JobState.SUCCEEDED),
            )
        finally:
            transport.close()

    def test_timed_out_child_is_reaped(self) -> None:
        """Fix01：运行超时后必须清理并回收子进程（reaped_count 增加）。"""
        transport = self.make_transport()
        try:
            before = transport.reaped_count
            task = make_task(
                job_id="rp-1", attempt_id="a", idempotency_key="rpk-1", payload="slow"
            )
            task = TaskEnvelope(
                job_id=task.job_id,
                attempt_id=task.attempt_id,
                idempotency_key=task.idempotency_key,
                deadline=utc_now() + timedelta(milliseconds=40),
                project_scope=task.project_scope,
                payload=task.payload,
            )
            transport.submit(task)
            time.sleep(0.25)
            self.assertIs(transport.status(task.job_id).state, JobState.TIMED_OUT)
            self.assertGreater(transport.reaped_count, before)
        finally:
            transport.close()

    def test_output_filename_does_not_use_job_id(self) -> None:
        """Fix01：输出文件名为独立随机安全名，job_id 不直接决定路径。"""
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="ch-name-1",
                attempt_id="a",
                idempotency_key="chn-1",
                payload="ok",
            )
            transport.submit(task)
            state, _ = compare._tick_until_settled(transport, task.job_id)
            self.assertIs(state, JobState.SUCCEEDED)
            # 通过安全名 API 校验：输出名独立生成、不含 job_id
            from experiments.exp09_agent_transport.transports import _safe_output_name

            name = _safe_output_name(task)
            self.assertNotIn(task.job_id, name)
            self.assertTrue(name.startswith("out-"))
            # 两次调用生成不同名，说明随机独立而非由 job_id 派生
            self.assertNotEqual(name, _safe_output_name(task))
        finally:
            transport.close()

    def test_output_path_escape_rejected(self) -> None:
        """Fix01：输出路径若逃出隔离临时目录，必须被拒绝。"""
        from experiments.exp09_agent_transport.transports import _check_inside

        with tempfile.TemporaryDirectory(prefix="exp09-escape-") as root:
            outside = Path(root).parent / "escape.txt"
            with self.assertRaises(TransportError):
                _check_inside(Path(root), outside)
            inside = Path(root) / "out-abc.dat"
            self.assertEqual(_check_inside(Path(root), inside), str(inside.resolve()))

    def test_child_exec_count_verifies_no_reexecution(self) -> None:
        """Fix01：禁止固定布尔值——用真实 exec_count 验证重复提交不重执行。"""
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="ec-1", attempt_id="a", idempotency_key="eck-1", payload="ok"
            )
            ack1 = transport.submit(task)
            self.assertFalse(ack1.duplicate)
            after_first = transport.exec_count
            ack2 = transport.submit(task)
            self.assertTrue(ack2.duplicate)
            self.assertEqual(transport.exec_count, after_first)
        finally:
            transport.close()


class ScenarioMatrixTests(unittest.TestCase):
    def test_all_scenarios_pass(self) -> None:
        outcomes = compare.run_all()
        failures = [o for o in outcomes if not o.ok]
        self.assertEqual(failures, [])
        self.assertEqual(len(outcomes), len(compare.SCENARIOS) * 2)

    def test_matrix_deterministic_shape(self) -> None:
        first = compare.render_matrix(compare.run_all())
        second = compare.render_matrix(compare.run_all())
        # 耗时字段是实测值，两次运行不完全相同；只比较结构（场景列与通过/未通过列）。
        def shape(rendered: str) -> list[tuple[str, str, str]]:
            rows: list[tuple[str, str, str]] = []
            for line in rendered.splitlines():
                parts = [part.strip() for part in line.split("|")]
                if len(parts) >= 6 and parts[1] in compare.SCENARIOS:
                    rows.append((parts[1], parts[2].split(" ")[0], parts[3].split(" ")[0]))
            return rows

        self.assertEqual(shape(first), shape(second))


class _Fix02IdempotencyIndexMixin:
    """Fix02 P0：后续尝试（第 2、3 次）幂等索引与身份绑定。"""

    def make_transport(self):  # pragma: no cover - override
        raise NotImplementedError

    def _wait_final(self, transport, job_id: str, timeout_s: float = 3.0) -> None:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if transport.status(job_id).state in (
                JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.TIMED_OUT
            ):
                return
            time.sleep(0.02)
        raise AssertionError(f"{job_id} did not settle in {timeout_s}s")

    def test_second_and_third_attempt_replay_duplicate_no_reexec(self) -> None:
        transport = self.make_transport()
        try:
            first = make_task(job_id="f2-1", attempt_id="a1", idempotency_key="f2k-1", payload="ok")
            transport.submit(first)
            self._wait_final(transport, "f2-1")
            second = make_task(
                job_id="f2-1", attempt_id="a2", idempotency_key="f2k-2", payload="ok", attempt_no=2
            )
            a2 = transport.submit(second)
            self.assertFalse(a2.duplicate)
            self._wait_final(transport, "f2-1")
            third = make_task(
                job_id="f2-1", attempt_id="a3", idempotency_key="f2k-3", payload="ok", attempt_no=3
            )
            a3 = transport.submit(third)
            self.assertFalse(a3.duplicate)
            count = transport.exec_count
            # 原样重放第 2、3 次 → duplicate，且不增加执行次数
            r2 = transport.submit(second)
            r3 = transport.submit(third)
            self.assertTrue(r2.duplicate)
            self.assertTrue(r3.duplicate)
            self.assertEqual(r2.attempt_id, "a2")
            self.assertEqual(r3.attempt_id, "a3")
            self.assertEqual(transport.exec_count, count)
        finally:
            transport.close()

    def test_old_key_still_resolves_to_original_attempt(self) -> None:
        transport = self.make_transport()
        try:
            first = make_task(job_id="f2-old", attempt_id="a1", idempotency_key="f2old-1", payload="ok")
            transport.submit(first)
            self._wait_final(transport, "f2-old")
            second = make_task(
                job_id="f2-old", attempt_id="a2", idempotency_key="f2old-2", payload="ok", attempt_no=2
            )
            transport.submit(second)
            replay = transport.submit(first)
            self.assertTrue(replay.duplicate)
            self.assertEqual(replay.attempt_id, "a1")
            self.assertEqual(replay.idempotency_key, "f2old-1")
        finally:
            transport.close()

    def test_cross_project_and_cross_task_key_reuse_rejected(self) -> None:
        transport = self.make_transport()
        try:
            first = make_task(
                job_id="f2-x", attempt_id="a1", idempotency_key="f2x", payload="ok",
                project_scope="proj-a",
            )
            transport.submit(first)
            # 跨项目复用键
            with self.assertRaises(TransportError):
                transport.submit(
                    make_task(
                        job_id="f2-x", attempt_id="a2", idempotency_key="f2x",
                        payload="ok", project_scope="proj-b", attempt_no=2,
                    )
                )
            # 跨任务复用键
            with self.assertRaises(TransportError):
                transport.submit(
                    make_task(job_id="f2-y", attempt_id="a3", idempotency_key="f2x", payload="ok")
                )
        finally:
            transport.close()

    def test_unknown_attempt_does_not_auto_dispatch(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="f2-u", attempt_id="a1", idempotency_key="f2u-1", payload="hang"
            )
            transport.submit(task)
            before = transport.exec_count
            # 反复查询状态/结果不得触发任何自动重派
            for _ in range(3):
                self.assertIs(transport.status("f2-u").state, JobState.UNKNOWN)
                self.assertFalse(transport.result("f2-u").known)
            self.assertEqual(transport.exec_count, before)
            # 只有显式新 attempt 才允许继续
            retry = make_task(
                job_id="f2-u", attempt_id="a2", idempotency_key="f2u-2", payload="ok", attempt_no=2
            )
            ack = transport.submit(retry)
            self.assertTrue(ack.accepted)
            self.assertFalse(ack.duplicate)
        finally:
            transport.close()


class HttpStubFix02Tests(_Fix02IdempotencyIndexMixin, unittest.TestCase):
    def make_transport(self):
        stub = LocalHttpStubTransport()
        stub.start()
        return stub

    def test_cancel_running_http_slow_is_cancelled(self) -> None:
        """Fix02：HTTP 替身 slow 运行中取消应进入 CANCELLED（不依赖宽松集合）。"""
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="f2-race-http", attempt_id="a1", idempotency_key="f2rh", payload="slow"
            )
            transport.submit(task)
            self.assertIs(transport.status(task.job_id).state, JobState.RUNNING)
            cancelled = transport.cancel(task.job_id)
            self.assertIs(cancelled.state, JobState.CANCELLED)
            self.assertIs(transport.result(task.job_id).state, JobState.CANCELLED)
        finally:
            transport.close()

    def test_timeout_then_late_injection_still_timed_out(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="f2-late-http",
                attempt_id="a1",
                idempotency_key="f2lh",
                payload="slow",
            )
            task = TaskEnvelope(
                job_id=task.job_id,
                attempt_id=task.attempt_id,
                idempotency_key=task.idempotency_key,
                deadline=utc_now() + timedelta(milliseconds=50),
                project_scope=task.project_scope,
                payload=task.payload,
            )
            transport.submit(task)
            time.sleep(0.2)
            # 不先 poll，直接收到迟到结果 → 结算入口先检查截止时间，仍须 TIMED_OUT
            result = transport.complete_late(task.job_id, attempt_id="a1", ok=True)
            self.assertIs(result.state, JobState.TIMED_OUT)
        finally:
            transport.close()

    def test_late_injection_binds_attempt(self) -> None:
        transport = self.make_transport()
        try:
            first = make_task(
                job_id="f2-bind-http", attempt_id="a1", idempotency_key="f2bh-1", payload="hang"
            )
            second = make_task(
                job_id="f2-bind-http", attempt_id="a2", idempotency_key="f2bh-2",
                payload="slow", attempt_no=2,
            )
            transport.submit(first)
            transport.submit(second)
            # 旧 attempt 注入不得改写当前 attempt
            result = transport.complete_late("f2-bind-http", attempt_id="a1", ok=True)
            self.assertIs(result.state, JobState.RUNNING)
            self.assertEqual(result.attempt_id, "a2")
            # 当前 attempt 注入才生效
            result2 = transport.complete_late("f2-bind-http", attempt_id="a2", ok=True)
            self.assertIs(result2.state, JobState.SUCCEEDED)
        finally:
            transport.close()


class ChildStubFix02Tests(_Fix02IdempotencyIndexMixin, unittest.TestCase):
    def make_transport(self):
        return FixedChildProcessTransport()

    def test_cancel_race_child_exited_before_poll_strict(self) -> None:
        """Fix02 P1：子进程已退出（exit 0）→ 取消前必须结算 SUCCEEDED，保留 exit_code/输出。"""
        transport = self.make_transport()
        try:
            task = make_task(job_id="f2-race", attempt_id="a1", idempotency_key="f2r", payload="ok")
            transport.submit(task)
            time.sleep(0.6)  # 子进程已退出，尚未 poll
            cancelled = transport.cancel(task.job_id)
            self.assertIs(cancelled.state, JobState.SUCCEEDED)
            result = transport.result(task.job_id)
            self.assertIs(result.state, JobState.SUCCEEDED)
            self.assertEqual(result.exit_code, 0)
            self.assertEqual(result.output, "child-ok")
        finally:
            transport.close()

    def test_cancel_race_child_exited_nonzero_is_failed(self) -> None:
        """退出码非 0 → FAILED，保留退出码，不得宽松断言为 CANCELLED 或 SUCCEEDED。"""
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="f2-race-fail", attempt_id="a1", idempotency_key="f2rf", payload="fail"
            )
            transport.submit(task)
            time.sleep(0.6)
            cancelled = transport.cancel(task.job_id)
            self.assertIs(cancelled.state, JobState.FAILED)
            self.assertEqual(transport.result(task.job_id).exit_code, 1)
        finally:
            transport.close()

    def test_child_timeout_s_is_effective(self) -> None:
        """Fix02：child_timeout_s 真实生效，不是无效配置。"""
        transport = FixedChildProcessTransport(child_timeout_s=0.1)
        try:
            task = make_task(
                job_id="f2-ct", attempt_id="a1", idempotency_key="f2ct", payload="slow"
            )
            transport.submit(task)
            time.sleep(0.45)
            status = transport.status(task.job_id)
            self.assertIs(status.state, JobState.TIMED_OUT)
            self.assertEqual(status.detail, "child_timeout_s exceeded")
            self.assertGreater(transport.reaped_count, 0)
        finally:
            transport.close()

    def test_child_timeout_s_validation(self) -> None:
        with self.assertRaises(TransportError):
            FixedChildProcessTransport(child_timeout_s=0)
        with self.assertRaises(TransportError):
            FixedChildProcessTransport(child_timeout_s=-1)

    def test_late_injection_binds_job_and_attempt(self) -> None:
        """Fix02：迟到注入绑定 job_id + attempt；旧尝试不污染新尝试；终态不可改写。"""
        transport = self.make_transport()
        try:
            first = make_task(
                job_id="f2-bind", attempt_id="a1", idempotency_key="f2b-1", payload="hang"
            )
            second = make_task(
                job_id="f2-bind", attempt_id="a2", idempotency_key="f2b-2",
                payload="slow", attempt_no=2,
            )
            transport.submit(first)
            transport.submit(second)
            stale = transport.inject_late_result("f2-bind", "a1", ok=True)
            self.assertFalse(stale["applied"])
            self.assertEqual(stale["reason"], "attempt_mismatch")
            self.assertIs(transport.status("f2-bind").state, JobState.RUNNING)
            current = transport.inject_late_result("f2-bind", "a2", ok=True)
            self.assertTrue(current["applied"])
            self.assertIs(transport.status("f2-bind").state, JobState.SUCCEEDED)
            # 终态之后再注入不得改写
            after = transport.inject_late_result("f2-bind", "a2", ok=False)
            self.assertFalse(after["applied"])
            self.assertIs(transport.status("f2-bind").state, JobState.SUCCEEDED)
        finally:
            transport.close()

    def test_timeout_without_poll_then_late_is_still_timed_out(self) -> None:
        transport = self.make_transport()
        try:
            task = make_task(
                job_id="f2-late-to", attempt_id="a1", idempotency_key="f2lto", payload="slow"
            )
            task = TaskEnvelope(
                job_id=task.job_id,
                attempt_id=task.attempt_id,
                idempotency_key=task.idempotency_key,
                deadline=utc_now() + timedelta(milliseconds=50),
                project_scope=task.project_scope,
                payload=task.payload,
            )
            transport.submit(task)
            time.sleep(0.2)
            injected = transport.inject_late_result("f2-late-to", "a1", ok=True)
            self.assertFalse(injected["applied"])
            self.assertIs(transport.status("f2-late-to").state, JobState.TIMED_OUT)
        finally:
            transport.close()


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# Fix03 反例（先于修复加入；在 Fix02 上必须失败）
# ---------------------------------------------------------------------------


class Fix03HttpLateAttemptGuardTests(unittest.TestCase):
    """Fix03-1：complete_late 的 attempt_id 缺失/空白/错误编号必须拒绝或忽略。"""

    def _transport(self):
        http_stub = LocalHttpStubTransport()
        http_stub.start()
        return http_stub

    def _two_attempts(self, stub):
        first = make_task(
            job_id="f3-http", attempt_id="a1", idempotency_key="f3h-1", payload="hang"
        )
        second = make_task(
            job_id="f3-http", attempt_id="a2", idempotency_key="f3h-2",
            payload="slow", attempt_no=2,
        )
        stub.submit(first)
        stub.submit(second)

    def test_complete_late_rejects_missing_attempt(self) -> None:
        stub = self._transport()
        try:
            self._two_attempts(stub)
            before = stub.status("f3-http").state
            self.assertIs(before, JobState.RUNNING)
            result = stub.complete_late("f3-http", ok=True)  # attempt_id 缺省
            self.assertIs(result.state, JobState.RUNNING)
            self.assertIs(stub.status("f3-http").state, JobState.RUNNING)
            self.assertEqual(stub.status("f3-http").attempt_id, "a2")
        finally:
            stub.close()

    def test_complete_late_rejects_blank_attempt(self) -> None:
        stub = self._transport()
        try:
            self._two_attempts(stub)
            result = stub.complete_late("f3-http", attempt_id="   ", ok=True)
            self.assertIs(result.state, JobState.RUNNING)
            self.assertIs(stub.status("f3-http").state, JobState.RUNNING)
        finally:
            stub.close()

    def test_complete_late_rejects_wrong_attempt(self) -> None:
        stub = self._transport()
        try:
            self._two_attempts(stub)
            result = stub.complete_late("f3-http", attempt_id="a1", ok=True)
            self.assertIs(result.state, JobState.RUNNING)
            self.assertIs(stub.status("f3-http").state, JobState.RUNNING)
        finally:
            stub.close()

    def test_complete_late_accepts_correct_attempt(self) -> None:
        """正例保留：正确编号的成功注入仍然生效。"""
        stub = self._transport()
        try:
            self._two_attempts(stub)
            result = stub.complete_late("f3-http", attempt_id="a2", ok=True)
            self.assertIs(result.state, JobState.SUCCEEDED)
            self.assertIs(stub.status("f3-http").state, JobState.SUCCEEDED)
        finally:
            stub.close()


class Fix03ChildTimingTests(unittest.TestCase):
    """Fix03-2：查询延迟不得被误判为子进程超时。"""

    def test_late_poll_after_quick_exit_is_success(self) -> None:
        transport = FixedChildProcessTransport(child_timeout_s=0.3)
        try:
            task = make_task(
                job_id="f3-fast", attempt_id="a1", idempotency_key="f3fast",
                payload="fast-ok", deadline_offset_s=30,
            )
            transport.submit(task)
            # 先观察子进程已退出（确定性完成观察），再等到超过 child_timeout_s 才首次查询
            proc = transport._procs[task.job_id]
            proc.wait(timeout=5.0)
            self.assertEqual(proc.returncode, 0)
            time.sleep(0.42)
            status = transport.status(task.job_id)
            result = transport.result(task.job_id)
            self.assertIs(status.state, JobState.SUCCEEDED, status.detail)
            self.assertIs(result.state, JobState.SUCCEEDED)
            self.assertEqual(result.exit_code, 0)
        finally:
            transport.close()

    def test_late_poll_after_quick_fail_is_failed(self) -> None:
        transport = FixedChildProcessTransport(child_timeout_s=0.3)
        try:
            task = make_task(
                job_id="f3-fast-fail", attempt_id="a1", idempotency_key="f3ff",
                payload="fail", deadline_offset_s=30,
            )
            transport.submit(task)
            proc = transport._procs[task.job_id]
            proc.wait(timeout=5.0)
            self.assertEqual(proc.returncode, 1)
            time.sleep(0.42)
            status = transport.status(task.job_id)
            result = transport.result(task.job_id)
            self.assertIs(status.state, JobState.FAILED)
            self.assertIs(result.state, JobState.FAILED)
            self.assertEqual(result.exit_code, 1)
        finally:
            transport.close()

    def test_late_poll_cancel_after_quick_exit_is_result_not_cancel(self) -> None:
        transport = FixedChildProcessTransport(child_timeout_s=0.3)
        try:
            task = make_task(
                job_id="f3-fast-cancel", attempt_id="a1", idempotency_key="f3fc",
                payload="fast-ok", deadline_offset_s=30,
            )
            transport.submit(task)
            proc = transport._procs[task.job_id]
            proc.wait(timeout=5.0)
            time.sleep(0.42)
            status = transport.cancel(task.job_id)
            self.assertIs(status.state, JobState.SUCCEEDED)
            self.assertEqual(transport.result(task.job_id).exit_code, 0)
        finally:
            transport.close()

    def test_really_running_child_is_timed_out(self) -> None:
        transport = FixedChildProcessTransport(child_timeout_s=0.3)
        try:
            task = make_task(
                job_id="f3-slow", attempt_id="a1", idempotency_key="f3slow",
                payload="slow", deadline_offset_s=30,
            )
            transport.submit(task)
            time.sleep(0.6)
            status = transport.status(task.job_id)
            self.assertIs(status.state, JobState.TIMED_OUT)
            self.assertEqual(status.detail, "child_timeout_s exceeded")
            self.assertGreater(transport.reaped_count, 0)
        finally:
            transport.close()


class Fix03InjectTimeoutTests(unittest.TestCase):
    """Fix03-3：inject_late_result 必须先执行子进程时限检查。"""

    def test_inject_after_child_timeout_is_rejected_and_reaped(self) -> None:
        transport = FixedChildProcessTransport(child_timeout_s=0.01)
        try:
            task = make_task(
                job_id="f3-inj", attempt_id="a1", idempotency_key="f3inj",
                payload="slow", deadline_offset_s=30,
            )
            transport.submit(task)
            # 确定性等待：等到超过 child_timeout_s（用启动时刻计算，而不是脆弱睡眠）
            started = transport._pending[task.job_id]["started_at"]
            while time.monotonic() - started <= 0.03:
                time.sleep(0.002)
            injected = transport.inject_late_result("f3-inj", "a1", ok=True)
            self.assertFalse(injected["applied"])
            self.assertEqual(injected["state"], JobState.TIMED_OUT.value)
            status = transport.status("f3-inj")
            self.assertIs(status.state, JobState.TIMED_OUT)
            self.assertGreater(transport.reaped_count, 0)
        finally:
            transport.close()


class ChildSettlementTests(unittest.TestCase):
    def test_injection_cannot_replace_exit_before_first_poll(self) -> None:
        for payload, code, state in (("fail", 1, JobState.FAILED), ("ok", 0, JobState.SUCCEEDED)):
            with self.subTest(payload=payload):
                transport = FixedChildProcessTransport(child_timeout_s=5)
                self.addCleanup(transport.close)
                task = make_task(job_id="exit", attempt_id="a", idempotency_key="k",
                                 payload=payload, deadline_offset_s=30)
                transport.submit(task)
                self.assertEqual(transport._procs["exit"].wait(timeout=3), code)
                reply = transport.inject_late_result("exit", "a", ok=bool(code))
                self.assertFalse(reply["applied"])
                result = transport.result("exit")
                self.assertIs(result.state, state)
                self.assertEqual(result.exit_code, code)
                self.assertEqual(transport.reaped_count, 1)

    def test_injection_after_both_timeouts_reaps_once(self) -> None:
        from unittest.mock import patch

        transport = FixedChildProcessTransport(child_timeout_s=1)
        self.addCleanup(transport.close)
        task = make_task(job_id="both", attempt_id="a", idempotency_key="k",
                         payload="slow", deadline_offset_s=30)
        transport.submit(task)
        transport._pending["both"]["started_at"] -= 2
        with patch.object(protocol, "utc_now", return_value=task.deadline + timedelta(seconds=1)):
            reply = transport.inject_late_result("both", "a")
        self.assertFalse(reply["applied"])
        self.assertIs(transport.status("both").state, JobState.TIMED_OUT)
        self.assertEqual(transport.reaped_count, 1)
        for table in (transport._procs, transport._dirs, transport._pending, transport._outputs):
            self.assertNotIn("both", table)
        self.assertFalse(transport.inject_late_result("both", "a")["applied"])
        self.assertEqual(transport.reaped_count, 1)
