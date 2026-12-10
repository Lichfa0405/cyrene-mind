"""S3-25 审计判据测试：用内存库造样本，逐条钉住规则。"""

from __future__ import annotations

import importlib.util
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from cyrene_mind.adapters.sqlite_schema import SCHEMA_V1

TOOL_PATH = Path(__file__).resolve().parents[1] / "tools" / "s3_25_audit.py"


def _load_tool() -> Any:
    spec = importlib.util.spec_from_file_location("s3_25_audit", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


audit_tool = _load_tool()
SUBJECT = "100000000"


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    for statement in SCHEMA_V1:
        conn.execute(statement)
    return conn


def _add(
    conn: sqlite3.Connection,
    memory_id: str,
    content: str,
    *,
    key: str | None = None,
    kind: str = "semantic",
    confidence: float = 0.8,
    created_at: str = "2026-01-01T00:00:00Z",
    valid_from: str | None = None,
    metadata: dict[str, Any] | None = None,
    refs: tuple[tuple[str, str], ...] = (),
    subject_id: str = SUBJECT,
) -> None:
    payload: dict[str, Any] = {}
    if key is not None:
        payload["key"] = key
    if metadata:
        payload.update(metadata)
    conn.execute(
        "INSERT INTO memories (id, subject_id, kind, content, created_at, "
        "idempotency_key, content_sha256, confidence, valid_from, metadata_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            memory_id,
            subject_id,
            kind,
            content,
            created_at,
            f"idem-{memory_id}",
            f"sha-{memory_id}",
            confidence,
            valid_from,
            json.dumps(payload, ensure_ascii=False),
        ),
    )
    for system, source_id in refs:
        conn.execute(
            "INSERT INTO source_refs (memory_id, source_system, source_id) VALUES (?, ?, ?)",
            (memory_id, system, source_id),
        )


def _plugin_db(ids: tuple[int, ...]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE l0_profile (id INTEGER PRIMARY KEY, user_id TEXT, key TEXT, value TEXT)"
    )
    for row_id in ids:
        conn.execute(
            "INSERT INTO l0_profile (id, user_id, key, value) VALUES (?, ?, ?, ?)",
            (row_id, SUBJECT, f"k{row_id}", f"v{row_id}"),
        )
    return conn


def _semantic(conn: sqlite3.Connection) -> list[Any]:
    return audit_tool.load_memories(conn, SUBJECT)


def _rules(findings: list[Any]) -> list[str]:
    return [finding.rule_id for finding in findings]


def test_same_key_group_suggests_highest_confidence() -> None:
    conn = _db()
    _add(conn, "m1", "用户叫老王", key="称呼", confidence=0.6)
    _add(conn, "m2", "用户称呼是老王", key="称呼", confidence=0.9)
    findings = audit_tool.check_duplicates(_semantic(conn))
    assert _rules(findings) == ["DUP-SAME-KEY"]
    assert findings[0].memory_ids == ("m1", "m2")
    assert findings[0].evidence["suggested_keep"] == "m2"


def test_key_synonym_uses_noise_tokens() -> None:
    conn = _db()
    _add(conn, "m1", "老王", key="用户称呼")
    _add(conn, "m2", "老王", key="怎么称呼他")
    findings = audit_tool.check_duplicates(_semantic(conn))
    assert _rules(findings) == ["DUP-KEY-SYNONYM"]


def test_content_similar_with_different_keys() -> None:
    conn = _db()
    content = "用户是一名后端工程师，主要写 Python，已经工作五年。"
    _add(conn, "m1", content, key="职业")
    _add(conn, "m2", content, key="工作")
    findings = audit_tool.check_duplicates(_semantic(conn))
    assert _rules(findings) == ["DUP-CONTENT-SIMILAR"]


def test_distinct_facts_are_not_duplicates() -> None:
    conn = _db()
    _add(conn, "m1", "用户喜欢猫", key="宠物偏好")
    _add(conn, "m2", "用户喜欢徒步", key="运动偏好")
    assert audit_tool.check_duplicates(_semantic(conn)) == []


@pytest.mark.parametrize(
    ("content", "rule_id"),
    [
        ("正在改登录模块，进度 60%", "NF-PROCESS"),
        ("他今天心情不错", "NF-EMOTION"),
        ("重启了一次服务", "NF-OPLOG"),
        ("这周要交作业", "NF-TIMEBOUND"),
    ],
)
def test_non_fact_rules(content: str, rule_id: str) -> None:
    conn = _db()
    _add(conn, "m1", content, key="任意")
    findings = audit_tool.check_non_fact(_semantic(conn))
    assert _rules(findings) == [rule_id]
    assert findings[0].excerpts[0] == content[:40]


def test_stable_fact_is_not_non_fact() -> None:
    conn = _db()
    _add(conn, "m1", "用户每天喝两杯咖啡", key="饮食习惯")
    assert audit_tool.check_non_fact(_semantic(conn)) == []


def test_workflow_rule_is_not_operation_log() -> None:
    conn = _db()
    _add(conn, "m1", "重启服务前先设 future_task 约 5 分钟后自唤醒", key="重启工作流")
    assert audit_tool.check_non_fact(_semantic(conn)) == []


def test_shape_checks() -> None:
    conn = _db()
    _add(conn, "len", "长" * 121, key="长")
    _add(conn, "empty", "   ", key="空")
    _add(conn, "punct", "！！！", key="标点")
    _add(conn, "placeholder", "待补充", key="占位")
    _add(
        conn,
        "conflict",
        "用户 2026-12-31 要搬家",
        key="计划",
        created_at="2026-01-01T00:00:00Z",
    )
    findings = audit_tool.check_shape(_semantic(conn))
    got = {(finding.memory_ids[0], finding.rule_id) for finding in findings}
    assert got == {
        ("len", "SH-LEN"),
        ("empty", "SH-EMPTY"),
        ("punct", "SH-PUNCT"),
        ("placeholder", "SH-PLACEHOLDER"),
        ("conflict", "SH-CONTENT-TIME-CONFLICT"),
    }


def test_past_content_date_is_not_a_conflict() -> None:
    conn = _db()
    _add(conn, "m1", "用户 2025-01-01 开始写代码", key="经历", created_at="2026-01-01T00:00:00Z")
    assert audit_tool.check_shape(_semantic(conn)) == []


def test_provenance_matches_core_and_flags_plugin_orphan() -> None:
    conn = _db()
    _add(conn, "m1", "用户叫老王", key="用户称呼", refs=(("l0_profile", "1"),))
    _add(conn, "m2", "用户住在杭州", key="居住地", refs=(("l0_profile", "99"),))
    plugin = sqlite3.connect(":memory:")
    plugin.execute("CREATE TABLE l0_profile (id INTEGER PRIMARY KEY, key TEXT, value TEXT)")
    plugin.execute("INSERT INTO l0_profile (id, key, value) VALUES (1, '用户称呼', '用户叫老王')")
    plugin.execute("INSERT INTO l0_profile (id, key, value) VALUES (2, '任务外派倾向', '能外派就派出去')")
    findings, summary = audit_tool.check_provenance(
        _semantic(conn), audit_tool.load_plugin_index(plugin)
    )
    assert summary["status"] == "OK"
    assert summary["core_matched"] == 1
    assert summary["core_unmatched"] == 1
    assert summary["plugin_total"] == 2
    assert summary["plugin_matched"] == 1
    assert summary["orphans"] == 1
    assert summary["row_id_resolvable"] == 1
    assert set(_rules(findings)) == {"PROV-UNMATCHED-L0", "PROV-ORPHAN"}
    orphan = next(finding for finding in findings if finding.rule_id == "PROV-ORPHAN")
    assert orphan.memory_ids == ("plugin:2",)
    assert orphan.excerpts == ("能外派就派出去",)


def test_provenance_skips_when_plugin_db_missing() -> None:
    conn = _db()
    _add(conn, "m1", "用户叫老王", key="称呼", refs=(("l0_profile", "1"),))
    findings, summary = audit_tool.check_provenance(_semantic(conn), None)
    assert findings == []
    assert summary["status"] == "PLUGIN_DB_MISSING"


def test_subject_id_filters_out_other_users() -> None:
    conn = _db()
    _add(conn, "mine", "用户叫老王", key="称呼")
    _add(conn, "other", "用户叫小李", key="称呼", subject_id="999")
    assert [item.memory_id for item in _semantic(conn)] == ["mine"]


def test_tool_source_is_read_only() -> None:
    source = TOOL_PATH.read_text(encoding="utf-8")
    assert "mode=ro" in source
    assert "query_only" in source
    assert re.search(r"\b(INSERT|UPDATE|DELETE|DROP|VACUUM)\b", source) is None


def test_main_reports_missing_source(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = audit_tool.main(["--db", str(tmp_path / "missing.db")])
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "SOURCE_MISSING"


def test_main_end_to_end_with_json(tmp_path: Path) -> None:
    db_path = tmp_path / "core.db"
    conn = sqlite3.connect(db_path)
    for statement in SCHEMA_V1:
        conn.execute(statement)
    conn.commit()
    conn.close()
    # 用文件库再灌样本，验证 main 的只读打开与 JSON 输出。
    writer = sqlite3.connect(db_path)
    writer.row_factory = sqlite3.Row
    _add(writer, "m1", "他今天心情不错", key="心情")
    _add(writer, "m2", "用户叫老王", key="称呼", refs=(("l0_profile", "7"),))
    writer.commit()
    writer.close()

    out = tmp_path / "out.json"
    code = audit_tool.main(
        [
            "--db",
            str(db_path),
            "--json",
            str(out),
            "--plugin-db",
            str(tmp_path / "no-plugin.db"),
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["status"] == "OK"
    assert payload["semantic_total"] == 2
    assert payload["counts"]["non_fact"] == 1
    assert set(payload["findings"]) == {"duplicate", "non_fact", "shape", "provenance"}
    assert payload["provenance_summary"]["status"] == "PLUGIN_DB_MISSING"
    assert payload["plugin_status"] == "PLUGIN_MISSING"
    assert payload["counting_sql"]["semantic_total"]
    assert payload["rules"]["non_fact"]


def test_main_jsonl_mode_uses_content_fallback(tmp_path: Path) -> None:
    l0 = tmp_path / "l0_profile.jsonl"
    l0.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "id": "s322-a",
                        "key": "称呼",
                        "category": "identity",
                        "content": "用户叫老王",
                        "created_at": "2026-01-01T00:00:00Z",
                        "confidence": 0.8,
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "id": "s322-b",
                        "key": "心情",
                        "category": "affect",
                        "content": "他今天心情不错",
                        "created_at": "2026-01-02T00:00:00Z",
                        "confidence": 0.8,
                    },
                    ensure_ascii=False,
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    plugin = tmp_path / "plugin_l0.jsonl"
    plugin.write_text(
        json.dumps(
            {"id": 6, "key": "用户称呼", "category": "identity", "value": "用户叫老王"},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "out.json"
    code = audit_tool.main(
        ["--input", str(l0), "--plugin", str(plugin), "--json", str(out)]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["semantic_total"] == 2
    assert payload["counts"]["non_fact"] == 1
    assert payload["provenance_summary"]["method"] == "content_key"
    assert payload["provenance_summary"]["core_matched"] == 1
    assert payload["provenance_summary"]["core_unmatched"] == 1
    assert payload["provenance_summary"]["orphans"] == 0
