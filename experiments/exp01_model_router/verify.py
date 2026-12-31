"""One-command acceptance runner for EXP-01.

Usage (from repository root):
    python -m experiments.exp01_model_router.verify

Runs the synthetic acceptance suite and prints per-test results. Exit code 0
means every check passed; any failure or error returns 1.
"""

from __future__ import annotations

import platform
import sys
import unittest

MODULE = "experiments.exp01_model_router.test_model_router"


def main() -> int:
    print("EXP-01 model router acceptance (synthetic local stub, no network)")
    print(f"python={platform.python_version()} platform={platform.platform()}")
    suite = unittest.defaultTestLoader.loadTestsFromName(MODULE)
    runner = unittest.TextTestRunner(verbosity=2, stream=sys.stdout)
    result = runner.run(suite)
    total = result.testsRun
    failed = len(result.failures)
    errors = len(result.errors)
    skipped = len(result.skipped)
    passed = total - failed - errors - skipped
    print(
        f"summary: total={total} passed={passed} failed={failed} errors={errors} skipped={skipped}"
    )
    failure_details = result.failures + result.errors
    for test, trace in failure_details:
        print(f"--- {test} ---")
        print(trace)
    return 0 if result.wasSuccessful() and total > 0 and failed == 0 and errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
