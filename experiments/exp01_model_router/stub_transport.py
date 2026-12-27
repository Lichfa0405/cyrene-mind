"""Local stand-ins: virtual/real clocks and a scripted synthetic transport.

Nothing here opens a socket. The stub never stores the payload it is handed; it
only advances the injected clock by the scripted latency and returns a Reply.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .model_router import (
    AUTH_ERROR,
    INVALID_RESPONSE,
    RATE_LIMITED,
    REPLY_KINDS,
    SUCCESS,
    TIMEOUT,
    UNKNOWN_AFTER_SUBMIT,
    Reply,
)

__all__ = [
    "DEFAULT_ELAPSED_MS",
    "FakeClock",
    "MonotonicClock",
    "StubBehaviour",
    "StubTransport",
]

DEFAULT_ELAPSED_MS: Mapping[str, int] = {
    SUCCESS: 40,
    RATE_LIMITED: 10,
    AUTH_ERROR: 5,
    UNKNOWN_AFTER_SUBMIT: 60,
    INVALID_RESPONSE: 20,
}


class FakeClock:
    """Deterministic virtual clock in milliseconds; sleep advances instantly."""

    def __init__(self, start_ms: int = 0) -> None:
        if isinstance(start_ms, bool) or not isinstance(start_ms, int) or start_ms < 0:
            raise ValueError("start_ms must be a non-negative int")
        self._now_ms = start_ms

    def now_ms(self) -> int:
        return self._now_ms

    def sleep_ms(self, ms: int) -> None:
        if isinstance(ms, bool) or not isinstance(ms, int) or ms < 0:
            raise ValueError("ms must be a non-negative int")
        self._now_ms += ms

    def advance(self, ms: int) -> None:
        self.sleep_ms(ms)


class MonotonicClock:
    """Wall-clock monotonic source; sleep_ms really sleeps."""

    def __init__(self) -> None:
        self._origin_ns = time.monotonic_ns()

    def now_ms(self) -> int:
        return (time.monotonic_ns() - self._origin_ns) // 1_000_000

    def sleep_ms(self, ms: int) -> None:
        if isinstance(ms, bool) or not isinstance(ms, int) or ms < 0:
            raise ValueError("ms must be a non-negative int")
        if ms:
            time.sleep(ms / 1000.0)


@dataclass(frozen=True, slots=True)
class StubBehaviour:
    kind: str = SUCCESS
    elapsed_ms: int | None = None
    output: str = "[synthetic-output]"

    def __post_init__(self) -> None:
        if self.kind not in REPLY_KINDS:
            raise ValueError(f"unknown stub behaviour kind: {self.kind!r}")
        if self.elapsed_ms is not None:
            if isinstance(self.elapsed_ms, bool) or not isinstance(self.elapsed_ms, int) or self.elapsed_ms < 0:
                raise ValueError("elapsed_ms must be a non-negative int or None")


def _coerce_behaviour(value: Any) -> StubBehaviour:
    if isinstance(value, StubBehaviour):
        return value
    if isinstance(value, Mapping):
        allowed = {"kind", "elapsed_ms", "output"}
        extra = set(value) - allowed
        if extra:
            raise ValueError(f"unknown stub behaviour keys: {sorted(extra)}")
        return StubBehaviour(
            kind=value.get("kind", SUCCESS),
            elapsed_ms=value.get("elapsed_ms"),
            output=value.get("output", "[synthetic-output]"),
        )
    raise ValueError(f"unsupported stub behaviour: {value!r}")


class StubTransport:
    """Scripted synthetic transport keyed by (request_id, alias).

    ``on_invoke`` is an optional hook used only by concurrency tests to force
    interleaving. Call records store only (request_id, alias); payload is
    forwarded to nobody and never retained.
    """

    def __init__(
        self,
        scripts: Mapping[str, Mapping[str, Any]] | None = None,
        *,
        default_behaviour: StubBehaviour | Mapping[str, Any] | None = None,
        on_invoke: Callable[[str, str], None] | None = None,
    ) -> None:
        normalized: dict[str, dict[str, StubBehaviour]] = {}
        for request_id, per_alias in (scripts or {}).items():
            normalized[request_id] = {
                alias: _coerce_behaviour(behaviour)
                for alias, behaviour in per_alias.items()
            }
        self._scripts = normalized
        self._default = (
            _coerce_behaviour(default_behaviour)
            if default_behaviour is not None
            else StubBehaviour(kind=SUCCESS)
        )
        self._on_invoke = on_invoke
        self._lock = threading.Lock()
        self._calls: list[tuple[str, str]] = []

    def invoke(
        self,
        *,
        request_id: str,
        alias: str,
        payload: str | None,
        timeout_ms: int,
        clock: Any,
    ) -> Reply:
        del payload  # prompt is never stored or inspected
        with self._lock:
            self._calls.append((request_id, alias))
        if self._on_invoke is not None:
            self._on_invoke(request_id, alias)
        behaviour = self._scripts.get(request_id, {}).get(alias, self._default)
        if behaviour.kind == TIMEOUT and behaviour.elapsed_ms is None:
            elapsed = max(0, timeout_ms)
        elif behaviour.elapsed_ms is not None:
            elapsed = behaviour.elapsed_ms
        else:
            elapsed = DEFAULT_ELAPSED_MS[behaviour.kind]
        clock.sleep_ms(elapsed)
        output = behaviour.output if behaviour.kind == SUCCESS else None
        return Reply(kind=behaviour.kind, elapsed_ms=elapsed, output=output)

    def calls(self) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._calls)
