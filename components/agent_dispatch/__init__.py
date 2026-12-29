"""R3-B00 unified agent dispatch component (standalone, opt-in).

Public entry points:
- ``AgentDispatchService``: SQLite-backed dispatch, attempts, receipts, recovery
- ``SyntheticPlanner``: deterministic plan stub for the demiurge hand-off
- ``SyntheticAdapter`` / ``ManualHandoffAdapter``: synthetic and human executors
- ``LoopbackHttpAdapter`` / ``FixedScriptAdapter``: local-only real transports
"""
from __future__ import annotations

from .adapters import ManualHandoffAdapter, SyntheticAdapter
from .errors import (
    AdapterError,
    AuthorizationError,
    BackpressureError,
    ConflictError,
    DispatchError,
    NotFoundError,
    ResultRejected,
    TaskStateError,
    ValidationError,
)
from .planner import PLAN_SCHEMA, SyntheticPlanner
from .service import CONTRACT_VERSION, AgentDispatchService

__all__ = [
    "AdapterError",
    "AgentDispatchService",
    "AuthorizationError",
    "BackpressureError",
    "CONTRACT_VERSION",
    "ConflictError",
    "DispatchError",
    "ManualHandoffAdapter",
    "NotFoundError",
    "PLAN_SCHEMA",
    "ResultRejected",
    "SyntheticAdapter",
    "SyntheticPlanner",
    "TaskStateError",
    "ValidationError",
]
