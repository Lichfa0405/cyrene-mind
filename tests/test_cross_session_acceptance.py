"""Issue #12 acceptance: cross-session trustworthy recall in a temp SQLite DB.

The scenario itself lives in ``tools/cross_session_acceptance.py`` so it can be
re-run outside pytest. These tests pin two things:

* the capabilities the current Core can already satisfy (profile correction,
  old-version history, subject isolation, provenance, current-value recall);
* the three observed gaps, each with a machine-readable name, so a later fix
  must update the expectation instead of silently turning a known gap into a
  claimed pass.

The suite never touches the production database, the plugin or AstrBot.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cross_session"
RUNNER = REPO_ROOT / "tools" / "cross_session_acceptance.py"

sys.path.insert(0, str(REPO_ROOT / "tools"))
import cross_session_acceptance as scenario  # noqa: E402


def test_scenario_passes_supported_checks_and_marks_the_three_gaps(tmp_path):
    result = scenario.run_scenario(fixture_dir=FIXTURES, artifacts_dir=tmp_path)
    checks = {check["id"]: check for check in result["checks"]}

    assert result["summary"] == {
        "total": 15,
        "passed": 12,
        "gaps": 3,
        "failed": 0,
        "gap_names": [
            "no_evidence_returns_content",
            "old_value_ordering",
            "session_subject_wiring",
        ],
    }
    assert result["exit_code"] == scenario.EXIT_GAPS

    # Capabilities the current Core already provides.
    for check_id in (
        "A-01",
        "A-02",
        "A-03",
        "B-01",
        "B-02",
        "C-01",
        "C-02",
        "C-03",
        "C-06",
        "C-07",
        "C-08",
        "C-09",
    ):
        assert checks[check_id]["status"] == "pass", checks[check_id]

    assert checks["C-01"]["observed"]["snapshot"]["version"] == 2
    assert (
        checks["C-01"]["observed"]["preference:tone"]["value"] == "detailed"
    )
    assert checks["C-02"]["observed"]["history"][0]["version"] == 1
    assert (
        checks["C-02"]["observed"]["history"][0]["preference:tone"]["value"]
        == "concise"
    )
    assert (
        checks["C-06"]["observed"]["alpha_ids"]
        and not any(
            record_id.startswith("mem-beta-")
            for record_id in checks["C-06"]["observed"]["alpha_ids"]
        )
    )

    # C-07 resolves every returned ref back to a stored event and re-reads the
    # original text, subject and session through SQLiteStore.get_event.
    c07_hits = checks["C-07"]["observed"]["hits"]
    assert c07_hits
    assert all(hit["ok"] for hit in c07_hits)
    assert all(
        ref["resolved_event_id"] and ref["content_matches"]
        for hit in c07_hits
        for ref in hit["refs"]
    )

    # C-09 proves a non-empty ref is not enough: dangling and wrong-session refs
    # are both rejected by the same resolver.
    assert checks["C-09"]["observed"]["reasons"] == ["dangling", "session_mismatch"]

    # Gap 1: the previous-round rationale is returned but ranked after the
    # current round because the query has no temporal keyword.
    old_order = checks["C-04"]
    assert old_order["status"] == "gap"
    assert old_order["gap"] == "old_value_ordering"
    assert old_order["observed"]["new_rank"] < old_order["observed"]["old_rank"]

    # Gap 2: a never-recorded detail still returns unrelated records.
    abstention = checks["C-05"]
    assert abstention["status"] == "gap"
    assert abstention["gap"] == "no_evidence_returns_content"
    assert abstention["observed"]["ids"]

    # Gap 3: the current host mapper turns each session into its own subject.
    wiring = checks["W-01"]
    assert wiring["status"] == "gap"
    assert wiring["gap"] == "session_subject_wiring"
    assert (
        wiring["observed"]["session_a_subject_id"]
        != wiring["observed"]["session_b_subject_id"]
    )
    assert wiring["observed"]["next_session_ids"] == []

    # The offline artifacts are copied next to the result for inspection.
    assert (tmp_path / "s322_extract_a.jsonl").exists()
    assert (tmp_path / "s322_extract_b.jsonl").exists()
    assert (tmp_path / "projection_a.json").exists()
    assert (tmp_path / "projection_b.json").exists()


def test_cli_writes_per_check_json_and_jsonl_and_exits_1(tmp_path):
    json_path = tmp_path / "results.json"
    jsonl_path = tmp_path / "results.jsonl"

    completed = subprocess.run(
        [
            sys.executable,
            str(RUNNER),
            "--out-dir",
            str(tmp_path),
            "--json",
            str(json_path),
            "--jsonl",
            str(jsonl_path),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == scenario.EXIT_GAPS, completed.stdout + completed.stderr
    assert "3 gaps" in completed.stdout

    result = json.loads(json_path.read_text(encoding="utf-8"))
    lines = [
        json.loads(line)
        for line in jsonl_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert len(lines) == len(result["checks"]) == 15
    assert [line["id"] for line in lines] == [
        check["id"] for check in result["checks"]
    ]
    assert {line["status"] for line in lines} == {"pass", "gap"}
    assert all("gap" in line for line in lines)
