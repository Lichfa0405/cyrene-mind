"""Human-readable run of the synthetic EXP-01 scenarios (no network).

Usage (from repository root):
    python -m experiments.exp01_model_router.demo
    python -m experiments.exp01_model_router.demo --json
"""

from __future__ import annotations

import json
import sys
from typing import Any

from .model_router import Router
from .sample_data import build_request, load_catalog, load_scenarios
from .stub_transport import FakeClock, StubTransport


def run_demo(catalog_path: str | None = None, scenarios_path: str | None = None) -> list[dict[str, Any]]:
    providers, models = load_catalog(catalog_path)
    router = Router(providers, models)
    summaries: list[dict[str, Any]] = []
    for index, scenario in enumerate(load_scenarios(scenarios_path), start=1):
        request = build_request(scenario)
        script = scenario.get("stub_script") or {}
        prompt = scenario.get("prompt")
        transport = StubTransport({request.request_id: script})
        clock = FakeClock(0)
        result = router.execute(request, clock=clock, transport=transport, payload=prompt)
        serialized = json.dumps(result.to_dict(), ensure_ascii=False, sort_keys=True)
        prompt_stored = bool(prompt) and prompt in serialized
        summaries.append(
            {
                "index": index,
                "name": scenario.get("name", f"scenario-{index}"),
                "description": scenario.get("description", ""),
                "request": scenario["request"],
                "result": result,
                "calls": transport.calls(),
                "prompt_stored": prompt_stored,
            }
        )
    return summaries


def _print_human(summary: dict[str, Any]) -> None:
    result = summary["result"]
    plan = result.plan
    request = summary["request"]
    print(f"=== [{summary['index']}] {summary['name']} — {summary['description']}")
    print(
        "request: "
        f"id={request['request_id']} data_level={request['data_level']} "
        f"caps={request.get('required_capabilities', [])} "
        f"allowed={request.get('allowed_providers')} "
        f"grants={request.get('sensitive_egress_grants', [])} "
        f"budget_ms={request['budget_ms']} attempt_timeout_ms={request.get('attempt_timeout_ms')}"
    )
    print(
        f"plan: candidates={len(plan.candidates)} excluded={len(plan.excluded)} "
        f"planned_at_ms={plan.planned_at_ms} deadline_ms={plan.deadline_ms}"
    )
    for candidate in plan.candidates:
        print(
            f"  rank {candidate.rank}  {candidate.alias}  tier={candidate.tier}  "
            f"score={candidate.score:.2f}  {candidate.reason}"
        )
    for exclusion in plan.excluded:
        print(f"  excluded {exclusion.alias}  [{exclusion.code}] {exclusion.detail}")
    print(
        f"execution: status={result.status} stop_reason={result.stop_reason} "
        f"output={result.output!r}"
    )
    print(
        f"degradation: degraded={result.degraded} review_required={result.review_required} "
        f"permission_basis={result.permission_basis} "
        f"independent_consent={result.independent_consent} "
        f"outcome_unknown={result.outcome_unknown}"
    )
    for attempt in result.attempts:
        print(
            f"  attempt {attempt.attempt}  alias={attempt.alias}  elapsed_ms={attempt.elapsed_ms}  "
            f"result={attempt.result}  switch_reason={attempt.switch_reason}"
        )
    if not result.attempts:
        print("  (no attempt dispatched)")
    print(f"calls: {summary['calls']}")
    print(f"prompt_stored_in_result: {summary['prompt_stored']}")
    print()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in args
    summaries = run_demo()
    if as_json:
        payload = [
            {
                "name": item["name"],
                "request": item["request"],
                "calls": item["calls"],
                "prompt_stored": item["prompt_stored"],
                "result": item["result"].to_dict(),
            }
            for item in summaries
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("EXP-01 model router demo — synthetic catalog, local stub, fake clock, no network\n")
        for summary in summaries:
            _print_human(summary)
    stored = [item["name"] for item in summaries if item["prompt_stored"]]
    if stored:
        print(f"ERROR: prompt sentinel leaked into result for: {stored}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
