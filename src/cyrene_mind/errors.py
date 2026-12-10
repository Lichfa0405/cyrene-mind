"""Unified error model for the Cyrene core (contract v1, section 4).

The kernel recognises exactly the six error classes defined here. Callers branch
on ``code`` and never parse ``message``. Every error also states whether the
operation may be retried and, for multi-store writes, which part already
completed.
"""

from __future__ import annotations

from typing import TypedDict


class PartialProgress(TypedDict):
    """Progress of a partially completed multi-store operation.

    It only describes progress; it never carries business payload.
    """

    completed: list[str]
    pending: list[str]
    idempotency_key: str


class CyreneError(Exception):
    """Base class for every error raised by the kernel."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        partial: PartialProgress | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.partial = partial


class ValidationError(CyreneError):
    """A data invariant was violated, typically while building a DTO."""

    code = "validation_error"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        partial: PartialProgress | None = None,
    ) -> None:
        super().__init__(self.code, message, retryable=retryable, partial=partial)


class NotFound(CyreneError):
    """A record looked up by id does not exist."""

    code = "not_found"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        partial: PartialProgress | None = None,
    ) -> None:
        super().__init__(self.code, message, retryable=retryable, partial=partial)


class Conflict(CyreneError):
    """An idempotency key was reused with a different payload."""

    code = "conflict"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        partial: PartialProgress | None = None,
    ) -> None:
        super().__init__(self.code, message, retryable=retryable, partial=partial)


class ProviderUnavailable(CyreneError):
    """A model or vector provider timed out or returned 5xx."""

    code = "provider_unavailable"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = True,
        partial: PartialProgress | None = None,
    ) -> None:
        super().__init__(self.code, message, retryable=retryable, partial=partial)


class PolicyDenied(CyreneError):
    """The policy engine denied the operation."""

    code = "policy_denied"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        partial: PartialProgress | None = None,
    ) -> None:
        super().__init__(self.code, message, retryable=retryable, partial=partial)


class StorageError(CyreneError):
    """A storage operation failed.

    Retryability is partial: a half-completed multi-store write can converge by
    retrying with the same ``idempotency_key`` (default ``retryable=True``);
    callers that know the failure is permanent may pass ``retryable=False``.
    """

    code = "storage_error"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = True,
        partial: PartialProgress | None = None,
    ) -> None:
        super().__init__(self.code, message, retryable=retryable, partial=partial)


__all__ = [
    "Conflict",
    "CyreneError",
    "NotFound",
    "PartialProgress",
    "PolicyDenied",
    "ProviderUnavailable",
    "StorageError",
    "ValidationError",
]
