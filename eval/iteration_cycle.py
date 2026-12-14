"""Run one synthetic recall iteration; print evidence, never apply a change.

From the checkout: PYTHONPATH=src python -B -m eval.iteration_cycle
There are no data paths or tuning flags. Only the development winner may
reach the separate synthetic holdout, once per invocation. Repeating this
public benchmark is not evidence from a fresh or secret test set.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from typing import Final

from cyrene_mind.application.iteration_policy import select_iteration
from cyrene_mind.application.iteration_receipt import build_manifest
from cyrene_mind.application.proposal_evaluation import Trial

from . import proposal_replay as replay
from .iteration_candidates import (
    GENERATOR_VERSION,
    build_candidates,
    candidate_blockers,
    candidate_reasons,
)

_DEV_VERSION: Final = "s3-21-synthetic-canary-v1"


def _sha256(data: object) -> str:
    payload = json.dumps(data, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _config_sha256(names: Iterable[str]) -> str:
    # Names alone wouldn't detect e.g. a change to the score floor.
    return _sha256(
        {
            "dev_version": _DEV_VERSION,
            "generator_version": GENERATOR_VERSION,
            "top_k": replay._TOP_K,
            "baseline": asdict(replay._config(replay.Candidate.UNCHANGED)),
            "catalog": sorted(item.value for item in replay.Candidate),
            "candidates": {name: asdict(replay._config(replay.Candidate(name))) for name in names},
        }
    )


@dataclass(slots=True)
class _HoldoutCheck:
    """Spend the per-run budget before accessing even the fixture definitions."""

    attempted: bool = False
    version: str | None = None
    digest: str | None = None
    slices: dict[str, dict[str, int]] | None = None

    def measure_once(self, name: str) -> tuple[Trial, ...]:
        if self.attempted:
            raise ValueError("holdout already attempted")
        self.attempted = True
        from . import iteration_holdout as holdout

        self.version = holdout.HOLDOUT_VERSION
        self.digest = holdout.holdout_sha256()
        rows = holdout.measure_holdout(name)
        self.slices = holdout.holdout_slices(rows)
        return rows


def run_cycle() -> dict[str, object]:
    """Return an aggregate review receipt for the fixed, bounded experiment."""
    candidates = build_candidates()
    reasons = candidate_reasons(candidates, require_complete=True)
    blockers = candidate_blockers(candidates)
    config_hash = _config_sha256(candidates)
    # _cases() checks both file hashes against this map before replaying.
    dev_hash = _sha256(replay._SHA256)

    check = _HoldoutCheck()
    receipt = select_iteration(candidates, check.measure_once)
    measured = receipt.holdout is not None
    manifest = build_manifest(
        receipt,
        config_sha256=config_hash,
        dev_sha256=dev_hash,
        holdout_sha256=check.digest if measured else None,
    )
    return {
        **asdict(receipt),
        "dev_version": _DEV_VERSION,
        "top_k": replay._TOP_K,
        "generator_version": GENERATOR_VERSION,
        "candidate_reasons": reasons,
        "blocking_slices": blockers,
        "holdout_version": check.version if measured else None,
        "holdout_slices": check.slices if measured else None,
        "proposal": (
            {"candidate": receipt.selected, "requires_human_review": True}
            if receipt.decision == "propose"
            else None
        ),
        "manifest": manifest,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Emit one deterministic receipt, or fail without echoing inputs or paths."""
    parser = argparse.ArgumentParser(
        prog="python -m eval.iteration_cycle", description=__doc__, allow_abbrev=False
    )
    args = tuple(sys.argv[1:] if argv is None else argv)
    if args and args not in (("-h",), ("--help",)):
        parser.error("this offline cycle accepts no arguments")
    parser.parse_args(args)
    try:
        output = json.dumps(run_cycle(), allow_nan=False, sort_keys=True, indent=2)
    except (OSError, TypeError, ValueError):
        print("Could not validate offline iteration evidence.", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
