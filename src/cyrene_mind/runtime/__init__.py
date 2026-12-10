"""Runtime wiring: the composition root that puts Core on real storage."""

from cyrene_mind.runtime.composition import (
    FixedClock,
    Runtime,
    build_runtime,
    full_pipeline,
    legacy_pipeline,
)

__all__ = [
    "FixedClock",
    "Runtime",
    "build_runtime",
    "full_pipeline",
    "legacy_pipeline",
]
