"""Contract tests for frozen v1: eight data invariants and the six-class error model.

Invariants 1-6 are enforced by the DTOs in ``domain/models.py``. Invariants 7 and 8
are behavioural obligations that the frozen contract assigns to adapters/services,
so they are recorded here as boundary tests rather than fabricated DTO rejections:

* §3.7 "召回结果必须携带 source_refs，否则视为实现缺陷" — per ADR-0002 裁决一 this
  belongs to the adapter/recall implementation: S2-04 must never emit a hit without
  source_refs, and S2-05 asserts it end to end.
* §3.8 "同 idempotency_key 重复提交 = 无副作用（幂等）" — per ADR-0002 裁决一 this is a
  Repository + use-case obligation: S2-02 tests Fake-side idempotency and S2-03 tests
  composed idempotency/retry. A key reused with a different payload surfaces as
  ``Conflict`` (§4), not ``ValidationError``.
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    ProfileSnapshot,
    RecallHit,
    RecallQuery,
)
from cyrene_mind.errors import (
    Conflict,
    CyreneError,
    NotFound,
    PolicyDenied,
    ProviderUnavailable,
    StorageError,
    ValidationError,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def make_record(**overrides: object) -> MemoryRecord:
    values: dict[str, object] = {
        "record_id": "m-1",
        "subject_id": "cyrene",
        "kind": MemoryKind.SEMANTIC,
        "content": "prefers concise summaries",
        "created_at": NOW,
    }
    values.update(overrides)
    return MemoryRecord(**values)  # type: ignore[arg-type]


# --- Data invariants (§3) -------------------------------------------------


def test_invariant_1_datetimes_must_be_timezone_aware_utc() -> None:
    with pytest.raises(ValidationError):
        make_record(created_at=datetime(2026, 1, 1))  # noqa: DTZ001 - naive on purpose
    with pytest.raises(ValidationError):
        make_record(
            created_at=datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=8)))
        )  # aware but not UTC
    with pytest.raises(ValidationError):
        ProfileSnapshot(
            subject_id="cyrene",
            version=1,
            attributes={},
            updated_at=datetime(2026, 1, 1),  # noqa: DTZ001 - naive on purpose
        )
    with pytest.raises(ValidationError):
        EventEnvelope(
            event_id="e-1",
            subject_id="cyrene",
            event_type="chat",
            occurred_at=datetime(2026, 1, 1),  # noqa: DTZ001 - naive on purpose
            recorded_at=NOW,
        )


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_invariant_2_confidence_within_unit_interval(confidence: float) -> None:
    with pytest.raises(ValidationError):
        make_record(confidence=confidence)


def test_invariant_3_subject_id_must_not_be_blank() -> None:
    with pytest.raises(ValidationError):
        make_record(subject_id="   ")
    with pytest.raises(ValidationError):
        RecallQuery(subject_id="   ", query="where is the project")


def test_invariant_4_content_must_not_be_blank() -> None:
    with pytest.raises(ValidationError):
        make_record(content=" \n\t ")


def test_invariant_5_recall_limit_must_be_at_least_one() -> None:
    with pytest.raises(ValidationError):
        RecallQuery(subject_id="cyrene", query="where is the project", limit=0)


def test_invariant_6_profile_version_must_be_non_negative() -> None:
    with pytest.raises(ValidationError):
        ProfileSnapshot(subject_id="cyrene", version=-1, attributes={}, updated_at=NOW)
    # Monotonic increase is a repository obligation and is tested by S2-02/S2-03.


def test_invariant_7_source_refs_is_an_adapter_obligation() -> None:
    # Boundary record only (ADR-0002 裁决一): RecallHit has no DTO-level source_refs
    # check because contract v1 defines a missing source_ref as an implementation
    # defect; S2-04 must not emit such a hit, S2-05 asserts it end to end.
    hit = RecallHit(memory=make_record(), score=0.5, explanation="because")
    assert hit.source_refs == ()
    assert isinstance(hit.source_refs, tuple)


def test_invariant_8_idempotency_is_a_repository_obligation() -> None:
    # Boundary record only (ADR-0002 裁决一): idempotency lives in the repositories
    # and use cases; S2-02 covers Fake-side idempotency, S2-03 covers composed
    # idempotency/retry. A key reused with different payload maps to Conflict (§4).
    assert issubclass(Conflict, CyreneError)
    assert Conflict("idempotency key reused with different payload").retryable is False


# --- Error model (§4) -----------------------------------------------------


@pytest.mark.parametrize(
    ("error_cls", "expected_code", "expected_retryable"),
    [
        (ValidationError, "validation_error", False),
        (NotFound, "not_found", False),
        (Conflict, "conflict", False),
        (ProviderUnavailable, "provider_unavailable", True),
        (PolicyDenied, "policy_denied", False),
        (StorageError, "storage_error", True),
    ],
)
def test_error_class_has_fixed_code_and_retryable(
    error_cls: type[CyreneError], expected_code: str, expected_retryable: bool
) -> None:
    assert error_cls.code == expected_code
    error = error_cls("something went wrong")
    assert isinstance(error, CyreneError)
    assert error.code == expected_code
    assert error.retryable is expected_retryable
    assert error.partial is None
    assert str(error) == "something went wrong"


def test_storage_error_carries_partial_progress() -> None:
    partial = {
        "completed": ["event"],
        "pending": ["memory"],
        "idempotency_key": "idem-1",
    }
    error = StorageError("memory write failed", partial=partial)
    assert error.code == "storage_error"
    assert error.retryable is True
    assert error.partial == partial


def test_storage_error_allows_marking_failure_permanent() -> None:
    error = StorageError("disk is read-only", retryable=False)
    assert error.retryable is False
