"""脱敏约束：回放报告里不得出现题面、正文或记录 ID。"""

from __future__ import annotations

import json
from pathlib import Path

_REPORT = Path(__file__).resolve().parents[1] / "eval" / "results" / "replay_redacted.json"


def test_report_is_aggregate_only() -> None:
    data = json.loads(_REPORT.read_text(encoding="utf-8"))
    assert set(data) == {"n", "source", "reference_time", "overall", "by_category"}
    text = json.dumps(data, ensure_ascii=False)
    assert "query" not in text and "content" not in text
    assert "s322-" not in text, "报告里不得出现记录 ID 前缀"


def test_report_numbers_are_consistent() -> None:
    data = json.loads(_REPORT.read_text(encoding="utf-8"))
    total = data["overall"]["answer"] + data["overall"]["clarify"] + data["overall"]["blank"]
    assert total == data["n"]
    per_category = sum(v["n"] for v in data["by_category"].values())
    assert per_category == data["n"]
