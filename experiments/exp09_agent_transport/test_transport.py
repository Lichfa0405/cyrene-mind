"""EXP-09 验收测试：统一 submit/status/cancel/result 协议 + 两个模拟执行器。

仅标准库；本地回环；无真实 Agent / 凭据 / 工作目录访问。
"""

from __future__ import annotations

import json
import unittest
import urllib.request
from datetime import timedelta

from experiments.exp09_agent_transport import compare
from experiments.exp09_agent_transport.protocol import (
    Ack,
    JobState,
    JobStatus,
    TaskEnvelope,
    TransportError,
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
            second = make_task(job_id="i-2", attempt_id="a2", idempotency_key="ik-1")
            ack1 = transport.submit(first)
            ack2 = transport.submit(second)
            self.assertFalse(ack1.duplicate)
            self.assertTrue(ack2.duplicate)
            self.assertEqual(ack1.job_id, ack2.job_id)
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
