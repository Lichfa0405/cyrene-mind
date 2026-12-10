"""测试专用仓储桩：只做幂等去重，不检查载荷。

存在理由（S2-05b 补强项）
------------------------
`FakeMemoryRepository` / `FakeEventRepository` 在同一个 ``idempotency_key``
被换成不同载荷时会主动抛 ``Conflict``。这样一来「同 key 换载荷 → Conflict」
到底是谁判的，就分不清了：可能是仓储，也可能是 ``MemoryApplicationService``。

本模块提供另一组仓储桩，只按 key 去重、**永不**检查载荷差异。用它构造
``MemoryApplicationService``，就能把仓储的判定能力拿掉，单独观察 service 层
自己有没有组合幂等判断。结果记在 ``docs/STAGE2_ACCEPTANCE.md`` 的「已知不足」。

这些桩只服务于测试，不是生产 Adapter，也不属于冻结的 Ports 契约。
"""

from __future__ import annotations

from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryRecord,
    ProfileSnapshot,
    RecallHit,
    RecallQuery,
)

__all__ = ["DedupOnlyEventRepository", "DedupOnlyMemoryRepository"]


class DedupOnlyEventRepository:
    """按 ``idempotency_key`` 去重，但从不比较载荷是否相同。"""

    def __init__(self) -> None:
        self._events: dict[str, EventEnvelope] = {}
        self._seen_keys: set[str] = set()

    def append_event(self, event: EventEnvelope, *, idempotency_key: str) -> None:
        if idempotency_key in self._seen_keys:
            return
        self._seen_keys.add(idempotency_key)
        self._events[event.event_id] = event

    def get_event(self, event_id: str) -> EventEnvelope | None:
        return self._events.get(event_id)


class DedupOnlyMemoryRepository:
    """按 ``idempotency_key`` 去重，但从不比较载荷是否相同。"""

    def __init__(self, *, profile: ProfileSnapshot | None = None) -> None:
        self._profile = profile
        self._records: dict[str, MemoryRecord] = {}
        self._seen_keys: set[str] = set()

    def save_memory(self, memory: MemoryRecord, *, idempotency_key: str) -> None:
        if idempotency_key in self._seen_keys:
            return
        self._seen_keys.add(idempotency_key)
        self._records[memory.record_id] = memory

    def recall(self, query: RecallQuery) -> tuple[RecallHit, ...]:
        """Return every stored record for the subject; matching is not the point here."""
        hits = [
            RecallHit(
                memory=memory,
                score=1.0,
                explanation="dedup-only stub",
                source_refs=memory.source_refs,
            )
            for memory in self._records.values()
            if memory.subject_id == query.subject_id
            and (not query.kinds or memory.kind in query.kinds)
        ]
        return tuple(hits[: query.limit])

    def get_profile(self, subject_id: str) -> ProfileSnapshot | None:
        if self._profile is not None and self._profile.subject_id == subject_id:
            return self._profile
        return None
