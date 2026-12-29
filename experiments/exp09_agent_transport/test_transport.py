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

from experiments.exp09_agent_transport import compare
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
        result = self.transport.complete_late(task.job_id, ok=True)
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


if __name__ == "__main__":
    unittest.main()
