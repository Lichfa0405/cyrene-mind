"""Run the Core recall next to the legacy plugin and compare, never take over.

Shadow Mode is deliberately one-way: the legacy plugin remains the only source
of user-visible replies. This module converts one AstrBot message, asks the
Core for recall hits, and compares those hits with the candidates the legacy
plugin already produced. It never writes a memory, never writes an event and
never calls back into the legacy plugin.

Exception isolation only covers this shadow path. :meth:`AstrBotShadowAdapter.compare`
catches failures from its own three stages (convert / recall / compare) so that
a broken shadow can never break the legacy reply. The legacy candidates are
passed in already computed; this module does not call legacy code and therefore
cannot swallow or rewrite its exceptions.

Invariant 7 (ADR-0002 ruling one): a recall hit without ``source_refs`` is not
output. Such hits are counted in ``dropped_missing_source_refs`` and left out of
the comparison.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Protocol

from cyrene_mind.adapters.astrbot_mapping import to_event_envelope
from cyrene_mind.domain.models import EventEnvelope, RecallHit, RecallQuery

__all__ = [
    "SKIP_MISSING_NAMESPACE",
    "SKIP_NON_PRIVATE",
    "SKIP_NO_RESOLVER",
    "SKIP_UNKNOWN_ACTOR",
    "STAGE_COMPARE",
    "STAGE_CONVERT",
    "STAGE_RECALL",
    "STAGE_RESOLVE",
    "AstrBotShadowAdapter",
    "RecallService",
    "ShadowDiff",
    "ShadowFailure",
]

STAGE_CONVERT: Final = "convert"
STAGE_RECALL: Final = "recall"
STAGE_COMPARE: Final = "compare"
STAGE_RESOLVE: Final = "resolve"

#: Reasons a message is deliberately kept out of the private pilot path.
SKIP_NON_PRIVATE: Final = "non_private"
SKIP_NO_RESOLVER: Final = "no_resolver"
SKIP_MISSING_NAMESPACE: Final = "missing_namespace"
SKIP_UNKNOWN_ACTOR: Final = "unknown_actor"

_LOGGER: Final = logging.getLogger(__name__)


class RecallService(Protocol):
    """The only Core capability Shadow Mode needs."""

    def recall(self, query: RecallQuery) -> Sequence[RecallHit]: ...


@dataclass(frozen=True, slots=True)
class ShadowFailure:
    """One captured shadow failure, shaped for structured logging."""

    stage: str
    error_type: str
    message: str
    stage_count: int
    total_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": "shadow_failure",
            "stage": self.stage,
            "error_type": self.error_type,
            "message": self.message,
            "stage_count": self.stage_count,
            "total_count": self.total_count,
        }

    def to_log_dict(self) -> dict[str, Any]:
        """Redacted log shape: no free-text exception message."""
        return {
            "event": "shadow_failure",
            "stage": self.stage,
            "error_type": self.error_type,
            "message_chars": len(self.message),
            "stage_count": self.stage_count,
            "total_count": self.total_count,
        }


@dataclass(frozen=True, slots=True)
class ShadowDiff:
    """Comparison between legacy candidates and Core recall, in memory only."""

    event_id: str
    subject_id: str
    query: str
    legacy: tuple[str, ...]
    shadow: tuple[str, ...]
    common: tuple[str, ...]
    only_legacy: tuple[str, ...]
    only_shadow: tuple[str, ...]
    order_equal: bool
    dropped_missing_source_refs: int

    def to_dict(self) -> dict[str, Any]:
        """Return the full in-memory record, including message text.

        Do not log this shape in production; use :meth:`to_log_dict` instead.
        """
        return {
            "event": "shadow_diff",
            "event_id": self.event_id,
            "subject_id": self.subject_id,
            "query": self.query,
            "legacy": list(self.legacy),
            "shadow": list(self.shadow),
            "common": list(self.common),
            "only_legacy": list(self.only_legacy),
            "only_shadow": list(self.only_shadow),
            "legacy_count": len(self.legacy),
            "shadow_count": len(self.shadow),
            "order_equal": self.order_equal,
            "dropped_missing_source_refs": self.dropped_missing_source_refs,
        }

    def to_log_dict(self) -> dict[str, Any]:
        """Return the redacted log shape: hashed identifiers plus counts only.

        ``to_dict()`` is for in-memory inspection and tests. Production logs
        must not carry message text, memory text or raw host/session ids, so
        :meth:`AstrBotShadowAdapter.compare` logs this reduced shape instead.
        """
        return {
            "event": "shadow_diff",
            "event_ref": _opaque_ref(self.event_id),
            "subject_ref": _opaque_ref(self.subject_id),
            "query_chars": len(self.query),
            "legacy_count": len(self.legacy),
            "shadow_count": len(self.shadow),
            "common_count": len(self.common),
            "only_legacy_count": len(self.only_legacy),
            "only_shadow_count": len(self.only_shadow),
            "order_equal": self.order_equal,
            "dropped_missing_source_refs": self.dropped_missing_source_refs,
        }


class AstrBotShadowAdapter:
    """Compare Core recall with legacy candidates without taking over.

    Args:
        service: Anything with a ``recall(RecallQuery)`` method, normally a
            :class:`~cyrene_mind.application.service.MemoryApplicationService`.
        enabled: Shadow is **off by default** so a fresh deployment keeps the
            legacy path untouched until someone turns it on deliberately.
        limit: Maximum number of Core hits requested per message.
        logger: Optional logger; tests may inject or use ``caplog`` instead.
        subject_map: Optional trusted ``namespace -> actor -> subject`` map.
            ``namespace`` is the host platform/connection instance and
            ``actor`` is the sender id; the session id is not part of the key,
            so a new session from the same actor inherits the mapping.
        subject_resolver: Optional ``(namespace, actor) -> subject`` resolver.
            Takes precedence over ``subject_map``. Returning ``None`` skips.
        private_only: When true, only ``private`` messages enter the pilot
            path. Group messages are skipped and never call Core.

    The pre-pilot behaviour is preserved when neither ``subject_map`` nor
    ``subject_resolver`` is supplied and ``private_only`` is false:
    ``session_id`` remains the Core subject. Entering the new private mode
    without a map or resolver skips every message instead of falling back to
    the session id.

    Shadow failures are counted per stage and never re-raised. Query
    :meth:`failure_counts` for ``convert`` / ``resolve`` / ``recall`` /
    ``compare`` plus ``total``. Query :meth:`skip_counts` for deliberate pilot
    exclusions (``non_private`` / ``no_resolver`` / ``missing_namespace`` /
    ``unknown_actor``) plus ``total``.
    """

    def __init__(
        self,
        service: RecallService,
        *,
        enabled: bool = False,
        limit: int = 10,
        logger: logging.Logger | None = None,
        subject_map: Mapping[str, Mapping[str, str]] | None = None,
        subject_resolver: Callable[[str, str], str | None] | None = None,
        private_only: bool = False,
    ) -> None:
        self._service = service
        self._enabled = enabled
        self._limit = limit
        self._logger = logger if logger is not None else _LOGGER
        self._stage_failures: dict[str, int] = {}
        self._skip_counts: dict[str, int] = {}
        # A trusted map keyed by (host namespace, actor), never by session id.
        # Copy it so a caller mutating the original cannot change a live run.
        self._subject_map = (
            None
            if subject_map is None
            else {namespace: dict(actors) for namespace, actors in subject_map.items()}
        )
        self._subject_resolver = subject_resolver
        self._private_only = private_only

    @property
    def enabled(self) -> bool:
        """Whether shadow comparison is currently switched on."""
        return self._enabled

    def enable(self) -> None:
        """Turn shadow comparison on."""
        self._enabled = True

    def disable(self) -> None:
        """Turn shadow comparison off; the legacy path is left untouched."""
        self._enabled = False

    def failure_counts(self) -> dict[str, int]:
        """Return cumulative failure counts per stage plus a ``total`` key."""
        counts = dict(self._stage_failures)
        counts["total"] = sum(self._stage_failures.values())
        return counts

    def skip_counts(self) -> dict[str, int]:
        """Return deliberate pilot exclusions per reason plus a ``total`` key."""
        counts = dict(self._skip_counts)
        counts["total"] = sum(self._skip_counts.values())
        return counts

    def compare(
        self,
        message: Mapping[str, Any],
        legacy_candidates: Sequence[str],
        *,
        recorded_at: datetime | None = None,
    ) -> ShadowDiff | None:
        """Run shadow comparison for one message.

        Args:
            message: The AstrBot message mapping accepted by
                :func:`~cyrene_mind.adapters.astrbot_mapping.to_event_envelope`.
                In private pilot mode it must also carry ``host_namespace``
                (the trusted platform/connection instance).
            legacy_candidates: Candidates produced by the legacy plugin. They
                are passed in already computed; this module never calls legacy
                code, so legacy exceptions propagate to their own caller.
            recorded_at: Optional Core observation time for deterministic runs.

        Returns:
            A :class:`ShadowDiff` when all stages succeed and shadow is enabled;
            ``None`` when disabled, skipped, or when any shadow stage fails.
            Failure details go to structured logs and :meth:`failure_counts`.
        """
        if not self._enabled:
            return None

        event = self._convert(message, recorded_at)
        if event is None:
            return None

        try:
            subject = self._resolve_subject(message, event)
        except Exception as exc:  # noqa: BLE001 - shadow must never raise
            self._record_failure(STAGE_RESOLVE, exc)
            return None
        if subject is None:
            return None

        recalled = self._recall(event, subject)
        if recalled is None:
            return None
        shadow, dropped = recalled

        diff = self._compare(event, subject, legacy_candidates, shadow, dropped)
        if diff is None:
            return None

        self._logger.info(
            json.dumps(diff.to_log_dict(), ensure_ascii=False, sort_keys=True)
        )
        return diff

    # --- subject / pilot gates -------------------------------------------

    def _resolve_subject(
        self, message: Mapping[str, Any], event: EventEnvelope
    ) -> str | None:
        """Return the trusted subject, or ``None`` when the pilot must skip."""
        if self._private_only and event.payload.get("message_type") != "private":
            self._skip(SKIP_NON_PRIVATE)
            return None

        new_mode = (
            self._private_only
            or self._subject_map is not None
            or self._subject_resolver is not None
        )
        if not new_mode:
            # Preserve the pre-pilot host mapping exactly.
            return event.subject_id

        if self._subject_map is None and self._subject_resolver is None:
            self._skip(SKIP_NO_RESOLVER)
            return None

        namespace = message.get("host_namespace")
        if not isinstance(namespace, str) or not namespace.strip():
            self._skip(SKIP_MISSING_NAMESPACE)
            return None

        actor = event.payload.get("actor")
        if not isinstance(actor, str) or not actor.strip():
            self._skip(SKIP_UNKNOWN_ACTOR)
            return None

        subject = self._lookup_subject(namespace, actor)
        if subject is None or not subject.strip():
            self._skip(SKIP_UNKNOWN_ACTOR)
            return None
        return subject

    def _lookup_subject(self, namespace: str, actor: str) -> str | None:
        if self._subject_resolver is not None:
            return self._subject_resolver(namespace, actor)
        if self._subject_map is None:
            return None
        return self._subject_map.get(namespace, {}).get(actor)

    def _skip(self, reason: str) -> None:
        count = self._skip_counts.get(reason, 0) + 1
        self._skip_counts[reason] = count
        record = {
            "event": "shadow_skip",
            "reason": reason,
            "reason_count": count,
            "total_count": sum(self._skip_counts.values()),
        }
        self._logger.info(json.dumps(record, ensure_ascii=False, sort_keys=True))

    # --- stages -----------------------------------------------------------

    def _convert(
        self, message: Mapping[str, Any], recorded_at: datetime | None
    ) -> EventEnvelope | None:
        try:
            return to_event_envelope(message, recorded_at=recorded_at)
        except Exception as exc:  # noqa: BLE001 - shadow must never raise
            self._record_failure(STAGE_CONVERT, exc)
            return None

    def _recall(
        self, event: EventEnvelope, subject_id: str
    ) -> tuple[tuple[str, ...], int] | None:
        try:
            query = RecallQuery(
                subject_id=subject_id,
                query=str(event.payload.get("content", "")),
                limit=self._limit,
            )
            kept: list[str] = []
            dropped = 0
            for hit in self._service.recall(query):
                if not hit.source_refs:
                    # Invariant 7 / ADR-0002 ruling one: never output it.
                    dropped += 1
                    continue
                kept.append(hit.memory.content)
            return tuple(kept), dropped
        except Exception as exc:  # noqa: BLE001 - shadow must never raise
            self._record_failure(STAGE_RECALL, exc)
            return None

    def _compare(
        self,
        event: EventEnvelope,
        subject_id: str,
        legacy_candidates: Sequence[str],
        shadow: tuple[str, ...],
        dropped: int,
    ) -> ShadowDiff | None:
        try:
            legacy = tuple(legacy_candidates)
            shadow_set = set(shadow)
            legacy_set = set(legacy)
            return ShadowDiff(
                event_id=event.event_id,
                subject_id=subject_id,
                query=str(event.payload.get("content", "")),
                legacy=legacy,
                shadow=shadow,
                common=tuple(item for item in legacy if item in shadow_set),
                only_legacy=tuple(item for item in legacy if item not in shadow_set),
                only_shadow=tuple(item for item in shadow if item not in legacy_set),
                order_equal=legacy == shadow,
                dropped_missing_source_refs=dropped,
            )
        except Exception as exc:  # noqa: BLE001 - shadow must never raise
            self._record_failure(STAGE_COMPARE, exc)
            return None

    # --- failure accounting ----------------------------------------------

    def _record_failure(self, stage: str, exc: Exception) -> None:
        stage_count = self._stage_failures.get(stage, 0) + 1
        self._stage_failures[stage] = stage_count
        total = sum(self._stage_failures.values())
        failure = ShadowFailure(
            stage=stage,
            error_type=type(exc).__name__,
            message=str(exc),
            stage_count=stage_count,
            total_count=total,
        )
        self._logger.warning(
            json.dumps(failure.to_log_dict(), ensure_ascii=False, sort_keys=True)
        )


def _opaque_ref(value: str) -> str:
    """Hash an identifier so logs can correlate it without exposing it."""
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
    return f"sha256:{digest}"
