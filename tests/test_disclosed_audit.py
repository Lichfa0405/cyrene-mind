"""Evidence, audit and provenance checks limited to the public regression material."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from cyrene_mind.application.pipeline import RecallResult
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery, SourceRef

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval import iteration_holdout  # noqa: E402
from eval.disclosed_audit import verify  # noqa: E402
from eval.disclosed_audit.replay import Hits, _case  # noqa: E402
from eval.disclosed_audit.report import check_row, report  # noqa: E402


def test_archived_verification_without_loading_selector() -> None:
    before = set(sys.modules)
    audit = verify.verify()
    assert "eval.evidence_candidate" not in set(sys.modules) - before
    assert audit["blind_status"] == "not_run" and audit["nominees"] == 0
    assert audit["decision"] == "hold" and not audit["applied"] and not audit["release_ready"]
    assert audit["dropped_required"] == [{"label": "syn-hold-v1-reschedule", "indices": [2]}]
    assert {
        s: (r["total"], r["baseline_correct"], r["candidate_correct"], r["regressed"])
        for s, r in audit["suites"].items()
    } == {
        "dev": (100, 76, 92, 0),
        "focused": (16, 8, 16, 0),
        "disclosed_regression": (12, 8, 9, 1),
    }


def test_wrong_receipt_pin_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify, "SAVED", "0" * 64)
    with pytest.raises(ValueError, match="digest"):
        verify.verify()


def test_changed_labels_or_truncated_rows_fail() -> None:
    saved = json.loads((verify._HERE / "disclosed_receipt.json").read_bytes())
    cases = {k: v["cases"] for k, v in saved["suites"].items()}
    cases["focused"][0]["label"] = "syn-not-in-public-data"
    with pytest.raises(ValueError, match="CLI mismatch"):
        report(cases)
    cases["focused"].pop()
    with pytest.raises(ValueError, match="missing or duplicate"):
        report(cases)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("selected", [2, 1]),
        ("selected", [1, 1]),
        ("lost_required", []),
        ("after", True),
        ("before", 1),
        ("original", [True, 2]),
    ],
)
def test_case_tampering_fails(field: str, bad: object) -> None:
    row = {
        "required": [1, 2],
        "forbidden": [],
        "original": [1, 2],
        "selected": [1],
        "lost_required": [2],
        "before": True,
        "after": False,
    }
    check_row(row)
    with pytest.raises(ValueError):
        check_row({**row, field: bad})


def test_optional_extra_is_not_a_correctness_gain() -> None:
    check_row(
        {
            "original": [0, 1],
            "selected": [0],
            "required": [0],
            "forbidden": [],
            "before": True,
            "after": True,
            "lost_required": [],
        }
    )


def test_reconstructed_hits_are_not_the_original_objects() -> None:
    def copied(_: str, hits: Hits) -> Hits:
        return tuple(replace(h) for h in hits)

    query, evidence = iteration_holdout._frozen_cases()[0]
    with pytest.raises(ValueError, match="rewritten"):
        _case(query, evidence, copied)


@pytest.mark.parametrize("stage", ["ranked", "gated", "references", "text"])
def test_silence_cannot_hide_a_contaminated_public_trace(
    stage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = MemoryApplicationService.recall

    def tamper(s: MemoryApplicationService, q: RecallQuery) -> RecallResult:
        result = original(s, q)
        if stage in ("ranked", "gated"):
            trace = getattr(result, stage)
            item = trace.items[-1]
            bad = replace(item, record=replace(item.record, subject_id="different"))
            setattr(result, stage, replace(trace, items=(*trace.items[:-1], bad)))
        elif stage == "references":
            hit = replace(result[0], source_refs=(SourceRef("synthetic", "different"),))
            return RecallResult(
                (hit, *result[1:]),
                ranked=result.ranked,
                gated=result.gated,
                trimmed=result.trimmed,
                stats=result.stats,
            )
        else:
            result.trimmed = replace(result.trimmed, text="x", used_chars=1)
        return result

    monkeypatch.setattr(MemoryApplicationService, "recall", tamper)
    query, evidence = iteration_holdout._frozen_cases()[0]
    with pytest.raises(ValueError, match="isolation"):
        _case(query, evidence, lambda *_: ())
