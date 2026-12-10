"""In-memory test doubles for the frozen v1 repositories and clock.

这是测试替身，不是生产 Adapter：行为语义以冻结契约 v1 与 ADR-0002 为准，
所有数据只保存在进程内存里，不落盘。

* 同一个 ``idempotency_key`` 重复提交相同载荷 → 无副作用（契约 §3.8）。
* 同一个 ``idempotency_key`` 提交不同载荷 → ``Conflict``（契约 §4）。
* ``get_profile()`` 属于 ``MemoryRepository``，不新增独立 Port；未预置时返回 ``None``。
* 失败注入只服务于测试，不属于正式 Protocol。
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryRecord,
    ProfileSnapshot,
    RecallHit,
    RecallQuery,
)
from cyrene_mind.domain.text import keyword_score, query_terms
from cyrene_mind.errors import Conflict, StorageError

__all__ = ["FakeClock", "FakeEventRepository", "FakeMemoryRepository"]


class _FailureInjector:
    """Count down injected failures; each armed write consumes one slot."""

    def __init__(self) -> None:
        self._remaining = 0

    def arm(self, times: int) -> None:
        self._remaining = times

    def reset(self) -> None:
        self._remaining = 0

    def maybe_fail(self, message: str) -> None:
        if self._remaining > 0:
            self._remaining -= 1
            raise StorageError(message)


class FakeMemoryRepository:
    """In-memory ``MemoryRepository`` with profile and failure injection."""

    def __init__(self, *, profile: ProfileSnapshot | None = None) -> None:
        self._profile = profile
        self._records: dict[str, MemoryRecord] = {}
        self._idempotency: dict[str, MemoryRecord] = {}
        self._failures = _FailureInjector()

    def save_memory(self, memory: MemoryRecord, *, idempotency_key: str) -> None:
        self._failures.maybe_fail("injected memory save failure")
        previous = self._idempotency.get(idempotency_key)
        if previous is not None:
            if previous != memory:
                raise Conflict(
                    f"idempotency key {idempotency_key!r} reused with a different payload"
                )
            return
        self._idempotency[idempotency_key] = memory
        self._records[memory.record_id] = memory

    def recall(self, query: RecallQuery) -> tuple[RecallHit, ...]:
        # 与 sqlite_store.recall 用同一套分词：契约测试两边跑，打分逻辑分叉
        # 会让所有上层测试（跑在假实现上）绿得毫无意义。
        terms = query_terms(query.query)
        hits: list[RecallHit] = []
        for memory in self._records.values():
            if memory.subject_id != query.subject_id:
                continue
            if query.kinds and memory.kind not in query.kinds:
                continue
            if terms:
                score, matched = keyword_score(memory.content, terms)
                explanation = f"matched {len(matched)} of {len(terms)} query terms"
            else:
                score = 0.0
                explanation = "no query terms"
            hits.append(
                RecallHit(
                    memory=memory,
                    score=score,
                    explanation=explanation,
                    source_refs=memory.source_refs,
                )
            )
        hits.sort(key=lambda hit: (-hit.score, hit.memory.record_id))
        return tuple(hits[: query.limit])

    def get_profile(self, subject_id: str) -> ProfileSnapshot | None:
        if self._profile is not None and self._profile.subject_id == subject_id:
            return self._profile
        return None

    def save_many(self, items: Iterable[tuple[MemoryRecord, str]]) -> int:
        """Write a batch atomically; a failure leaves the store untouched.

        This is a convenience for the shared store contract tests and is *not*
        part of the frozen Port. It mirrors ``SQLiteStore.save_many``: the
        return value counts newly inserted records, and any exception restores
        the pre-batch dictionaries before re-raising.
        """
        records = dict(self._records)
        idempotency = dict(self._idempotency)
        inserted = 0
        try:
            for memory, idempotency_key in items:
                known = (
                    idempotency_key in self._idempotency
                    or memory.record_id in self._records
                )
                self.save_memory(memory, idempotency_key=idempotency_key)
                if not known:
                    inserted += 1
        except BaseException:
            self._records = records
            self._idempotency = idempotency
            raise
        return inserted

    def fail_next_save(self, times: int = 1) -> None:
        self._failures.arm(times)

    def reset_failures(self) -> None:
        self._failures.reset()


class FakeEventRepository:
    """In-memory ``EventRepository`` with failure injection."""

    def __init__(self) -> None:
        self._events: dict[str, EventEnvelope] = {}
        self._idempotency: dict[str, EventEnvelope] = {}
        self._failures = _FailureInjector()

    def append_event(self, event: EventEnvelope, *, idempotency_key: str) -> None:
        self._failures.maybe_fail("injected event append failure")
        previous = self._idempotency.get(idempotency_key)
        if previous is not None:
            if previous != event:
                raise Conflict(
                    f"idempotency key {idempotency_key!r} reused with a different payload"
                )
            return
        self._idempotency[idempotency_key] = event
        self._events[event.event_id] = event

    def get_event(self, event_id: str) -> EventEnvelope | None:
        return self._events.get(event_id)

    def fail_next_append(self, times: int = 1) -> None:
        self._failures.arm(times)

    def reset_failures(self) -> None:
        self._failures.reset()


class FakeClock:
    """``Clock`` that always returns an injected, fixed UTC instant."""

    def __init__(self, now: datetime) -> None:
        self._now = now

    def now_utc(self) -> datetime:
        return self._now
