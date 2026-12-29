"""Error types for the Agent Dispatch component.

All errors raised by the service are explicit; callers can map them to CLI
exit codes or host responses without parsing free-form messages.
"""
from __future__ import annotations


class DispatchError(Exception):
    """Base class for all component errors."""


class ValidationError(DispatchError, ValueError):
    """Input does not match the public schema."""


class NotFoundError(DispatchError, KeyError):
    """A subject-scoped record does not exist or is invisible to the caller."""


class ConflictError(DispatchError):
    """An idempotency key is bound to a different payload or state."""


class AuthorizationError(DispatchError, PermissionError):
    """Cross-subject/cross-project access or an unauthorized executor reference."""


class BackpressureError(DispatchError):
    """Queue capacity is full; the caller should retry later."""


class TaskStateError(DispatchError):
    """The requested operation is not allowed in the current task state."""


class ResultRejected(DispatchError):
    """A result cannot be applied to the bound attempt."""

    def __init__(self, message: str, *, reason: str = "rejected") -> None:
        super().__init__(message)
        self.reason = reason


class AdapterError(DispatchError):
    """Executor adapter failed or returned an unknown/ambiguous outcome."""
