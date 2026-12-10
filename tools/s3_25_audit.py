#!/usr/bin/env python3
"""S3-25 · L0 画像只读审计。

四类检查：撞 key / 同义重复、非事实内容、形态问题、provenance 断点。
全程只读：核心库与插件库都以 ``file:...?mode=ro`` 打开，并置 ``query_only``。

用法::

    python tools/s3_25_audit.py --db <core.db> [--json out.json]
    python tools/s3_25_audit.py --db <core.db> --plugin-db <cyrene_memory.db>

判据全部写在下面的常量规则表里（正则 + 阈值），不靠散落的字面量判断。
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

DEFAULT_SUBJECT_ID: Final = "100000000"
DEFAULT_PLUGIN_DB: Final = (
    "/root/astrbot-data/data/plugin_data/astrbot_plugin_cyrene_memory/cyrene_memory.db"
)
DEFAULT_SUBJECT_ID_HELP: Final = (
    "过滤用的 subject_id；传错会静默返回空。默认 100000000。"
)

# --- 阈值（规则表的一部分） -------------------------------------------------
MAX_CONTENT_CHARS: Final = 120
CONTENT_SIMILARITY_THRESHOLD: Final = 0.75
KEY_SYNONYM_CONTENT_THRESHOLD: Final = 0.50
CONTENT_DATE_FUTURE_TOLERANCE_DAYS: Final = 0
EXCERPT_CHARS: Final = 40
PLUGIN_TABLE: Final = "l0_profile"
SEMANTIC: Final = "semantic"
CONTENT_DATE_PATTERN: Final = re.compile(
    r"(20\d{2})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*日?"
)


# --- 规则表 1/2：非事实内容 -------------------------------------------------
@dataclass(frozen=True)
class NonFactRule:
    """一条「L0 不该出现」的内容规则。"""

    rule_id: str
    label: str
    pattern: str
    action: str
    reason: str

    def compile(self) -> re.Pattern[str]:
        return re.compile(self.pattern)


NON_FACT_RULES: Final[tuple[NonFactRule, ...]] = (
    NonFactRule(
        rule_id="NF-PROCESS",
        label="过程描述",
        pattern=(
            r"正在(?:做|改|写|处理|进行|推进|经历|开发|实现|整理|测试|学|跑)|"
            r"进行中|进度\s*\d{1,3}\s*%|"
            r"已完成\s*\d{1,3}\s*%|未完成|还没(?:做|改|写|弄)完|收尾中|推进到"
        ),
        action="拆分：恒定事实留 L0，过程性短语降 L1；整条仅过程描述则删",
        reason="过程性状态会过期，不属于恒定画像。",
    ),
    NonFactRule(
        rule_id="NF-EMOTION",
        label="情绪转述",
        pattern=(
            r"(?:今天|最近|刚才|这会儿).{0,8}(?:心情|情绪)|"
            r"(?:心情|情绪)(?:不错|很好|不好|一般|稳定|低落|高涨|差)|"
            r"他(?:今天|最近)?(?:很|有点|比较)?(?:开心|难过|高兴|生气|焦虑|烦躁)"
        ),
        action="降 L2（长期事件）",
        reason="情绪是某一刻的事件，不是恒定事实。",
    ),
    NonFactRule(
        rule_id="NF-OPLOG",
        label="操作日志",
        pattern=(
            r"(?:重启|启动|停止|部署|安装|升级|回滚)(?:了|过)"
            r"(?:一次|一遍|一下)?\s*(?:服务|测试|脚本|命令|任务|程序|构建|迁移)?|"
            r"(?:跑|执行|运行)(?:了|过)\s*(?:一次|一遍)?|"
            r"完成(?:了)?\s*(?:一次|一遍)\s*(?:测试|部署)"
        ),
        action="降 L2（长期事件）",
        reason="操作日志属于事件流水，不应写进画像。",
    ),
    NonFactRule(
        rule_id="NF-TIMEBOUND",
        label="时效内容",
        pattern=(
            r"(?:这|本|下)(?:周|个月|月)|(?:今天|明天|后天|昨天)|月底|月初|"
            r"截止|deadline|要交|即将|马上要|近期要"
        ),
        action="删时效短语，保留稳定偏好；无法拆则整条降 L1",
        reason="带时限的待办会失效，属于工作记忆而非恒定事实。",
    ),
)

# --- 规则表 2/2：形态问题 ---------------------------------------------------
@dataclass(frozen=True)
class ShapeRule:
    rule_id: str
    label: str
    action: str
    reason: str


SHAPE_RULES: Final[tuple[ShapeRule, ...]] = (
    ShapeRule("SH-LEN", f"content 超过 {MAX_CONTENT_CHARS} 字", "拆分或压缩", "画像条目应短。"),
    ShapeRule("SH-EMPTY", "空串或纯空白", "删除", "没有信息量。"),
    ShapeRule("SH-PUNCT", "纯标点/符号", "删除", "没有信息量。"),
    ShapeRule("SH-PLACEHOLDER", "占位词", "删除或补全", "占位词不是事实。"),
    ShapeRule(
        "SH-CONTENT-TIME-CONFLICT",
        "content 里的完整日期晚于 created_at",
        "核对 created_at 与正文日期",
        "正文写了写入时尚未发生的日期，两个时间口径自相矛盾。",
    ),
)

PLACEHOLDER_VALUES: Final[frozenset[str]] = frozenset(
    {"暂无", "待补充", "待定", "无", "未知", "不详", "没有", "n/a", "na", "null", "none", "tbd"}
)
PUNCT_ONLY: Final = re.compile(r"^[\W_]+$", re.UNICODE)
NORMALISE: Final = re.compile(r"[\W_]+", re.UNICODE)
NUMERIC: Final = re.compile(r"-?\d+(?:\.\d+)?")
#: key 里不影响「指代对象」的噪声词；去掉后仍相同即视为同义 key。
KEY_NOISE_TOKENS: Final[tuple[str, ...]] = (
    "用户",
    "我的",
    "他的",
    "她的",
    "怎么",
    "如何",
    "请问",
    "我",
    "他",
    "她",
    "的",
    "是",
    "为",
    "了",
    "吗",
    "呢",
)


# --- 数据模型 ---------------------------------------------------------------


@dataclass(frozen=True)
class MemoryRow:
    memory_id: str
    kind: str
    content: str
    confidence: float
    created_at: datetime | None
    created_at_raw: str
    valid_from: datetime | None
    valid_from_raw: str | None
    metadata: dict[str, Any]
    source_refs: tuple[tuple[str, str], ...]

    @property
    def key(self) -> str:
        value = self.metadata.get("key")
        return "" if value is None else str(value).strip()


@dataclass(frozen=True)
class PluginRow:
    row_id: int
    key: str
    value: str


@dataclass(frozen=True)
class PluginIndex:
    """插件库 l0_profile 的行号与 key/value 索引，用于 provenance 对账。"""

    ids: frozenset[int]
    value_index: dict[str, tuple[int, ...]]
    key_index: dict[str, tuple[int, ...]]
    rows: tuple[PluginRow, ...]


@dataclass(frozen=True)
class Finding:
    category: str
    rule_id: str
    memory_ids: tuple[str, ...]
    excerpts: tuple[str, ...]
    criterion: str
    action: str
    evidence: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "rule_id": self.rule_id,
            "memory_ids": list(self.memory_ids),
            "excerpts": list(self.excerpts),
            "criterion": self.criterion,
            "action": self.action,
            "evidence": self.evidence,
        }


# --- 只读打开与读取 ---------------------------------------------------------


def connect_ro(path: str | Path) -> sqlite3.Connection:
    """以只读 URI 打开数据库，并禁止任何写入。"""
    resolved = Path(path).resolve()
    uri = f"file:{quote(str(resolved))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def load_memories(conn: sqlite3.Connection, subject_id: str) -> list[MemoryRow]:
    """按 subject_id 读出全部记忆及其来源引用。"""
    rows = conn.execute(
        "SELECT id, kind, content, confidence, created_at, valid_from, metadata_json "
        "FROM memories WHERE subject_id = ? ORDER BY id",
        (subject_id,),
    ).fetchall()
    refs: dict[str, list[tuple[str, str]]] = {}
    for ref in conn.execute(
        "SELECT memory_id, source_system, source_id FROM source_refs ORDER BY rowid"
    ):
        refs.setdefault(str(ref["memory_id"]), []).append(
            (str(ref["source_system"]), str(ref["source_id"]))
        )
    memories: list[MemoryRow] = []
    for row in rows:
        raw_created = str(row["created_at"])
        raw_valid = None if row["valid_from"] is None else str(row["valid_from"])
        try:
            metadata = json.loads(str(row["metadata_json"]))
        except json.JSONDecodeError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        memories.append(
            MemoryRow(
                memory_id=str(row["id"]),
                kind=str(row["kind"]),
                content=str(row["content"]),
                confidence=float(row["confidence"] or 0.0),
                created_at=_parse_ts(raw_created),
                created_at_raw=raw_created,
                valid_from=_parse_ts(raw_valid),
                valid_from_raw=raw_valid,
                metadata=metadata,
                source_refs=tuple(refs.get(str(row["id"]), ())),
            )
        )
    return memories


def load_plugin_index(conn: sqlite3.Connection) -> PluginIndex | None:
    """插件库 l0_profile 的行号 + key/value 索引；表不存在时返回 None。"""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (PLUGIN_TABLE,),
    ).fetchone()
    if exists is None:
        return None
    ids: set[int] = set()
    values: dict[str, list[int]] = {}
    keys: dict[str, list[int]] = {}
    rows: list[PluginRow] = []
    for row in conn.execute(f"SELECT id, key, value FROM {PLUGIN_TABLE}"):  # noqa: S608
        row_id = _as_int(str(row[0]))
        if row_id is None:
            continue
        ids.add(row_id)
        value = str(row[2] or "")
        key = str(row[1] or "")
        rows.append(PluginRow(row_id=row_id, key=key, value=value))
        if value.strip():
            values.setdefault(_normalise(value), []).append(row_id)
        if key.strip():
            keys.setdefault(_normalise(key), []).append(row_id)
    return PluginIndex(
        ids=frozenset(ids),
        value_index={key: tuple(sorted(value)) for key, value in values.items()},
        key_index={key: tuple(sorted(value)) for key, value in keys.items()},
        rows=tuple(rows),
    )


def load_plugin_jsonl(path: str | Path) -> PluginIndex:
    """从 plugin_l0.jsonl 读取插件行（字段：id / key / value）。"""
    ids: set[int] = set()
    values: dict[str, list[int]] = {}
    keys: dict[str, list[int]] = {}
    rows: list[PluginRow] = []
    for row in _read_jsonl(path):
        row_id = _as_int(str(row.get("id", "")))
        if row_id is None:
            continue
        ids.add(row_id)
        value = str(row.get("value", row.get("content", "")) or "")
        key = str(row.get("key", "") or "")
        rows.append(PluginRow(row_id=row_id, key=key, value=value))
        if value.strip():
            values.setdefault(_normalise(value), []).append(row_id)
        if key.strip():
            keys.setdefault(_normalise(key), []).append(row_id)
    return PluginIndex(
        ids=frozenset(ids),
        value_index={key: tuple(sorted(value)) for key, value in values.items()},
        key_index={key: tuple(sorted(value)) for key, value in keys.items()},
        rows=tuple(rows),
    )


def load_l0_jsonl(path: str | Path, subject_id: str) -> list[MemoryRow]:
    """从 l0_profile.jsonl 读取画像行；没有 subject_id 字段时视为已按单主体导出。"""
    memories: list[MemoryRow] = []
    for row in _read_jsonl(path):
        if "subject_id" in row and str(row["subject_id"]) != subject_id:
            continue
        raw_created = str(row.get("created_at", ""))
        raw_valid = row.get("valid_from")
        metadata: dict[str, Any] = {}
        if isinstance(row.get("metadata"), dict):
            metadata.update(row["metadata"])
        for field in ("key", "category", "event_time"):
            if row.get(field) is not None:
                metadata[field] = row[field]
        memories.append(
            MemoryRow(
                memory_id=str(row.get("id", "")),
                kind=str(row.get("kind", SEMANTIC)),
                content=str(row.get("content", "")),
                confidence=_as_float(row.get("confidence")),
                created_at=_parse_ts(raw_created),
                created_at_raw=raw_created,
                valid_from=_parse_ts(raw_valid),
                valid_from_raw=None if raw_valid is None else str(raw_valid),
                metadata=metadata,
                source_refs=_refs_from_row(row),
            )
        )
    return memories


def _read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no} 不是合法 JSON：{exc.msg}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"{path}:{line_no} 不是 JSON 对象")
            rows.append(value)
    return rows


def _refs_from_row(row: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    refs: list[tuple[str, str]] = []
    raw = row.get("source_refs")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                refs.append(
                    (str(item.get("source_system", "")), str(item.get("source_id", "")))
                )
    if row.get("source_system") is not None and row.get("source_id") is not None:
        refs.append((str(row["source_system"]), str(row["source_id"])))
    return tuple(refs)


def _as_float(value: object) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


# --- 小工具 -----------------------------------------------------------------


def _parse_ts(value: object) -> datetime | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        try:
            return datetime.fromtimestamp(float(value), UTC)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if NUMERIC.fullmatch(text):
        try:
            return datetime.fromtimestamp(float(text), UTC)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _normalise(text: str) -> str:
    return NORMALISE.sub("", text.casefold())


def _excerpt(text: str) -> str:
    return text[:EXCERPT_CHARS]


def _content_similarity(left: str, right: str) -> float:
    a, b = _normalise(left), _normalise(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _key_signature(key: str) -> str:
    text = _normalise(key)
    for token in KEY_NOISE_TOKENS:
        text = text.replace(_normalise(token), "")
    return text


def _keep_rank(memory: MemoryRow) -> tuple[float, float, str]:
    """保留优先级：置信度高 > 创建早 > id 小。"""
    created = memory.created_at.timestamp() if memory.created_at is not None else float("inf")
    return (-memory.confidence, created, memory.memory_id)


def _merge_text(memories: Sequence[MemoryRow], keep: MemoryRow) -> str:
    candidate = max(memories, key=lambda item: (len(item.content.strip()), item.memory_id))
    if len(candidate.content.strip()) > len(keep.content.strip()):
        return candidate.content.strip()
    return keep.content.strip()


def _finding(
    category: str,
    rule_id: str,
    memories: Sequence[MemoryRow],
    criterion: str,
    action: str,
    evidence: dict[str, Any] | None = None,
) -> Finding:
    return Finding(
        category=category,
        rule_id=rule_id,
        memory_ids=tuple(item.memory_id for item in memories),
        excerpts=tuple(_excerpt(item.content) for item in memories),
        criterion=criterion,
        action=action,
        evidence=evidence or {},
    )


# --- 检查 1：撞 key 与同义重复 ---------------------------------------------


class _UnionFind:
    def __init__(self, ids: Iterable[str]) -> None:
        self.parent = {item: item for item in ids}

    def find(self, item: str) -> str:
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != root:
            self.parent[item], item = root, self.parent[item]
        return root

    def union(self, left: str, right: str) -> None:
        a, b = self.find(left), self.find(right)
        if a != b:
            self.parent[b] = a

    def groups(self) -> list[list[str]]:
        buckets: dict[str, list[str]] = {}
        for item in self.parent:
            buckets.setdefault(self.find(item), []).append(item)
        return [sorted(group) for group in buckets.values() if len(group) > 1]


def check_duplicates(semantic: Sequence[MemoryRow]) -> list[Finding]:
    findings: list[Finding] = []
    by_id = {item.memory_id: item for item in semantic}

    # 1a. 同一个 metadata_json.key 出现多条
    by_key: dict[str, list[MemoryRow]] = {}
    for item in semantic:
        if item.key:
            by_key.setdefault(item.key, []).append(item)
    for key, group in sorted(by_key.items()):
        if len(group) < 2:
            continue
        keep = min(group, key=_keep_rank)
        findings.append(
            _finding(
                "duplicate",
                "DUP-SAME-KEY",
                group,
                f"metadata_json.key 相同：{key!r}（{len(group)} 条）",
                f"保留 {keep.memory_id}；合并后文本：{_merge_text(group, keep)}",
                {
                    "key": key,
                    "suggested_keep": keep.memory_id,
                    "suggested_text": _merge_text(group, keep),
                    "count": len(group),
                },
            )
        )

    # 1b. key 不同但指向同一件事：噪声词去掉后同义，或内容高度相似
    uf = _UnionFind(item.memory_id for item in semantic)
    strong: dict[tuple[str, str], tuple[str, float, float]] = {}
    for index, left in enumerate(semantic):
        for right in semantic[index + 1 :]:
            if left.key and right.key and left.key == right.key:
                continue
            content_sim = _content_similarity(left.content, right.content)
            key_sig_left, key_sig_right = _key_signature(left.key), _key_signature(right.key)
            key_synonym = (
                len(key_sig_left) >= 2
                and key_sig_left == key_sig_right
                and content_sim >= KEY_SYNONYM_CONTENT_THRESHOLD
            )
            content_synonym = content_sim >= CONTENT_SIMILARITY_THRESHOLD
            if not (key_synonym or content_synonym):
                continue
            rule = "DUP-KEY-SYNONYM" if key_synonym else "DUP-CONTENT-SIMILAR"
            pair = tuple(sorted((left.memory_id, right.memory_id)))
            strong[pair] = (rule, content_sim, 1.0 if key_synonym else 0.0)
            uf.union(left.memory_id, right.memory_id)

    for group_ids in uf.groups():
        group = [by_id[item] for item in group_ids]
        best_rule = "DUP-CONTENT-SIMILAR"
        best_sim = 0.0
        for pair, (rule, similarity, _) in strong.items():
            if pair[0] in group_ids and pair[1] in group_ids:
                if rule == "DUP-KEY-SYNONYM":
                    best_rule = rule
                best_sim = max(best_sim, similarity)
        keep = min(group, key=_keep_rank)
        keys = sorted({item.key for item in group if item.key})
        findings.append(
            _finding(
                "duplicate",
                best_rule,
                group,
                (
                    f"key 不同但内容相似：content 相似度 {best_sim:.2f}"
                    f"（阈值 {CONTENT_SIMILARITY_THRESHOLD:.2f}；"
                    f"key 同义阈值 {KEY_SYNONYM_CONTENT_THRESHOLD:.2f}）"
                ),
                f"人工复核后保留 {keep.memory_id}；合并后文本：{_merge_text(group, keep)}",
                {
                    "keys": keys,
                    "similarity": round(best_sim, 4),
                    "suggested_keep": keep.memory_id,
                    "suggested_text": _merge_text(group, keep),
                },
            )
        )
    return findings


# --- 检查 2：非事实内容 -----------------------------------------------------


def check_non_fact(semantic: Sequence[MemoryRow]) -> list[Finding]:
    compiled = [(rule, rule.compile()) for rule in NON_FACT_RULES]
    findings: list[Finding] = []
    for item in semantic:
        for rule, pattern in compiled:
            match = pattern.search(item.content)
            if match is None:
                continue
            findings.append(
                Finding(
                    category="non_fact",
                    rule_id=rule.rule_id,
                    memory_ids=(item.memory_id,),
                    excerpts=(_excerpt(item.content),),
                    criterion=f"{rule.label}：/{rule.pattern}/",
                    action=rule.action,
                    evidence={
                        "matched": match.group(0),
                        "reason": rule.reason,
                        "content_length": len(item.content),
                    },
                )
            )
            break
    return findings


# --- 检查 3：形态问题 -------------------------------------------------------


def check_shape(semantic: Sequence[MemoryRow]) -> list[Finding]:
    findings: list[Finding] = []
    rules = {rule.rule_id: rule for rule in SHAPE_RULES}
    for item in semantic:
        stripped = item.content.strip()
        if not stripped:
            findings.append(_shape(item, rules["SH-EMPTY"], "content 为空或纯空白"))
            continue
        if PUNCT_ONLY.fullmatch(stripped):
            findings.append(_shape(item, rules["SH-PUNCT"], f"content 只有标点：{stripped!r}"))
            continue
        if _normalise(stripped) in PLACEHOLDER_VALUES:
            findings.append(
                _shape(item, rules["SH-PLACEHOLDER"], f"content 是占位词：{stripped!r}")
            )
            continue
        if len(item.content) > MAX_CONTENT_CHARS:
            findings.append(
                _shape(
                    item,
                    rules["SH-LEN"],
                    f"content 长度 {len(item.content)} > {MAX_CONTENT_CHARS}",
                )
            )
        if item.created_at is not None:
            conflict = _content_date_conflict(item)
            if conflict is not None:
                findings.append(
                    _shape(
                        item,
                        rules["SH-CONTENT-TIME-CONFLICT"],
                        (
                            f"content 写 {conflict}，created_at="
                            f"{item.created_at.date().isoformat()}"
                        ),
                    )
                )
    return findings


def _content_date_conflict(item: MemoryRow) -> str | None:
    """返回第一个晚于 created_at（含容差）的完整日期；没有冲突则返回 None。"""
    if item.created_at is None:
        return None
    created = item.created_at.date()
    for year, month, day in CONTENT_DATE_PATTERN.findall(item.content):
        try:
            content_date = datetime(int(year), int(month), int(day), tzinfo=UTC).date()
        except ValueError:
            continue
        if (content_date - created).days > CONTENT_DATE_FUTURE_TOLERANCE_DAYS:
            return content_date.isoformat()
    return None


def _shape(item: MemoryRow, rule: ShapeRule, detail: str) -> Finding:
    return Finding(
        category="shape",
        rule_id=rule.rule_id,
        memory_ids=(item.memory_id,),
        excerpts=(_excerpt(item.content),),
        criterion=f"{rule.label}；{detail}",
        action=rule.action,
        evidence={"reason": rule.reason, "content_length": len(item.content)},
    )


# --- 检查 4：provenance 断点 ------------------------------------------------


def check_provenance(
    semantic: Sequence[MemoryRow], plugin: PluginIndex | None
) -> tuple[list[Finding], dict[str, Any]]:
    """Core L0 与插件 l0_profile 按 key+content 对账；插件侧多出的行列为孤儿。"""
    summary: dict[str, Any] = {
        "status": "OK" if plugin is not None else "PLUGIN_DB_MISSING",
        "method": "content_key",
        "note": "",
        "semantic_total": len(semantic),
        "core_matched": 0,
        "core_unmatched": 0,
        "plugin_total": 0,
        "plugin_matched": 0,
        "orphans": 0,
        "row_id_resolvable": 0,
    }
    if plugin is None:
        summary["note"] = "插件库不可读，provenance 未判定。"
        return [], summary

    findings: list[Finding] = []
    used: set[int] = set()
    saw_refs = False
    for item in semantic:
        refs = [(system, sid) for system, sid in item.source_refs if system == PLUGIN_TABLE]
        if refs:
            saw_refs = True
        match = _match_plugin_content(item, plugin, used)
        if match is None:
            findings.append(
                Finding(
                    category="provenance",
                    rule_id="PROV-UNMATCHED-L0",
                    memory_ids=(item.memory_id,),
                    excerpts=(_excerpt(item.content),),
                    criterion="Core L0 条目在插件 l0_profile 中找不到同 key+content 的行",
                    action="按「迁移后被删/被改」处理：确认后补回插件或从 L0 删除",
                    evidence={"key": item.key, "source_refs": [list(ref) for ref in item.source_refs]},
                )
            )
            continue
        used.add(match)
        summary["core_matched"] += 1
        if refs and any(_as_int(sid) in plugin.ids for _, sid in refs):
            summary["row_id_resolvable"] += 1

    orphans = [row for row in plugin.rows if row.row_id not in used]
    for row in orphans:
        findings.append(
            Finding(
                category="provenance",
                rule_id="PROV-ORPHAN",
                memory_ids=(f"plugin:{row.row_id}",),
                excerpts=(_excerpt(row.value),),
                criterion=(
                    f"插件 l0_profile 第 {row.row_id} 行（key={row.key!r}）"
                    "在 Core L0 中找不到对应条目"
                ),
                action="确认是迁移遗漏还是插件侧新增；决定补进 L0 或标记废弃",
                evidence={
                    "plugin_id": row.row_id,
                    "key": row.key,
                    "value_excerpt": _excerpt(row.value),
                },
            )
        )

    summary["core_unmatched"] = len(semantic) - summary["core_matched"]
    summary["plugin_total"] = len(plugin.rows)
    summary["plugin_matched"] = len(used)
    summary["orphans"] = len(orphans)
    if saw_refs:
        summary["method"] = "content_key+source_refs"
    summary["note"] = (
        "l0_profile.jsonl 的 id 是 Core memory id，plugin_l0.jsonl 的 id 是插件行号，"
        "两套 id 空间不同；按 key+content 精确对账。"
    )
    return findings, summary


def _match_plugin_content(
    item: MemoryRow, plugin: PluginIndex, used: set[int]
) -> int | None:
    """按 content 精确匹配尚未占用的插件 value；多条时用 key 收窄到唯一。"""
    candidates = [
        row_id
        for row_id in plugin.value_index.get(_normalise(item.content), ())
        if row_id not in used
    ]
    if len(candidates) == 1:
        return candidates[0]
    if candidates and item.key:
        keyed = [
            row_id
            for row_id in candidates
            if row_id in plugin.key_index.get(_normalise(item.key), ())
        ]
        if len(keyed) == 1:
            return keyed[0]
    return None


def _as_int(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# --- 汇总与输出 -------------------------------------------------------------


def audit(memories: Sequence[MemoryRow], plugin: PluginIndex | None) -> dict[str, Any]:
    semantic = [item for item in memories if item.kind == SEMANTIC]
    duplicate = check_duplicates(semantic)
    non_fact = check_non_fact(semantic)
    shape = check_shape(semantic)
    provenance, provenance_summary = check_provenance(semantic, plugin)
    findings = {
        "duplicate": duplicate,
        "non_fact": non_fact,
        "shape": shape,
        "provenance": provenance,
    }
    return {
        "semantic_total": len(semantic),
        "episodic_total": sum(1 for item in memories if item.kind != SEMANTIC),
        "findings": findings,
        "counts": {key: len(value) for key, value in findings.items()},
        "provenance_summary": provenance_summary,
    }


def _rule_table() -> dict[str, list[dict[str, str]]]:
    return {
        "non_fact": [
            {
                "rule_id": rule.rule_id,
                "label": rule.label,
                "pattern": rule.pattern,
                "action": rule.action,
                "reason": rule.reason,
            }
            for rule in NON_FACT_RULES
        ],
        "shape": [
            {
                "rule_id": rule.rule_id,
                "label": rule.label,
                "action": rule.action,
                "reason": rule.reason,
            }
            for rule in SHAPE_RULES
        ],
        "duplicate": [
            {
                "rule_id": "DUP-SAME-KEY",
                "label": "metadata_json.key 相同",
                "action": "保留置信度最高、创建最早的一条，合并文本取更长者",
            },
            {
                "rule_id": "DUP-KEY-SYNONYM",
                "label": (
                    f"key 去噪声后相同且内容相似度 >= {KEY_SYNONYM_CONTENT_THRESHOLD:.2f}"
                ),
                "action": "人工复核后合并；默认保留置信度最高、创建最早的一条",
            },
            {
                "rule_id": "DUP-CONTENT-SIMILAR",
                "label": f"key 不同且内容相似度 >= {CONTENT_SIMILARITY_THRESHOLD:.2f}",
                "action": "人工复核后合并；默认保留置信度最高、创建最早的一条",
            },
        ],
        "thresholds": [
            {"name": "MAX_CONTENT_CHARS", "value": str(MAX_CONTENT_CHARS)},
            {"name": "CONTENT_SIMILARITY_THRESHOLD", "value": f"{CONTENT_SIMILARITY_THRESHOLD:.2f}"},
            {
                "name": "KEY_SYNONYM_CONTENT_THRESHOLD",
                "value": f"{KEY_SYNONYM_CONTENT_THRESHOLD:.2f}",
            },
            {"name": "CONTENT_DATE_FUTURE_TOLERANCE_DAYS",
             "value": str(CONTENT_DATE_FUTURE_TOLERANCE_DAYS)},
        ],
    }


def counting_sql(subject_id: str) -> dict[str, str]:
    quoted = subject_id.replace("'", "''")
    where = f"subject_id = '{quoted}' AND kind = 'semantic'"
    return {
        "semantic_total": f"SELECT COUNT(*) FROM memories WHERE {where};",
        "duplicate_same_key_groups": (
            "SELECT COUNT(*) FROM (SELECT json_extract(metadata_json,'$.key') AS k "
            f"FROM memories WHERE {where} AND k IS NOT NULL AND k <> '' "
            "GROUP BY k HAVING COUNT(*) > 1);"
        ),
        "duplicate_synonym_candidates": (
            f"SELECT COUNT(*) FROM memories WHERE {where};  -- 分母；同义判定在脚本规则表"
        ),
        "non_fact_candidates": (
            f"SELECT COUNT(*) FROM memories WHERE {where};  -- 分母；非事实判定在脚本规则表"
        ),
        "overlong_content": (
            f"SELECT COUNT(*) FROM memories WHERE {where} AND LENGTH(content) > {MAX_CONTENT_CHARS};"
        ),
        "blank_content": (
            f"SELECT COUNT(*) FROM memories WHERE {where} AND TRIM(content) = '';"
        ),
        "content_date_conflict": (
            f"SELECT COUNT(*) FROM memories WHERE {where} "
            "AND content LIKE '%20%';  -- 分母；正文完整日期与 created_at 的比较在脚本规则表"
        ),
        "provenance_refs": (
            "SELECT COUNT(*) FROM source_refs AS r JOIN memories AS m ON m.id = r.memory_id "
            f"WHERE m.subject_id = '{quoted}' AND m.kind = 'semantic' "
            f"AND r.source_system = '{PLUGIN_TABLE}';"
        ),
        "plugin_l0_profile_rows": f"SELECT COUNT(*) FROM {PLUGIN_TABLE};  -- 在插件库执行",
    }


def print_summary(payload: dict[str, Any]) -> None:
    counts = payload["counts"]
    provenance = payload["provenance_summary"]
    print(f"subject_id={payload['subject_id']}  semantic={payload['semantic_total']}  "
          f"episodic={payload['episodic_total']}")
    print(
        "污染计数："
        f"duplicate={counts['duplicate']}（同 key "
        f"{sum(1 for f in payload['findings']['duplicate'] if f['rule_id'] == 'DUP-SAME-KEY')}）  "
        f"non_fact={counts['non_fact']}  shape={counts['shape']}  "
        f"provenance={counts['provenance']}"
    )
    print(
        "provenance："
        f"Core 对上 {provenance['core_matched']}/{provenance['semantic_total']}，"
        f"对不上 {provenance['core_unmatched']}；"
        f"插件 {provenance['plugin_total']} 行，孤儿 {provenance['orphans']}；"
        f"method={provenance['method']}"
    )
    if provenance.get("note"):
        print(f"  注：{provenance['note']}")
    print("\n规则表（同一份也写进 JSON 的 rules 字段）：")
    for group, rules in payload["rules"].items():
        if group == "thresholds":
            continue
        for rule in rules:
            detail = rule.get("pattern") or rule.get("label", "")
            print(f"  [{rule['rule_id']}] {detail} -> {rule['action']}")

    print("\n明细：")
    for category, findings in payload["findings"].items():
        if not findings:
            print(f"  {category}: 0 条")
            continue
        print(f"  {category}: {len(findings)} 条")
        for finding in findings:
            ids = ",".join(finding["memory_ids"])
            excerpt = finding["excerpts"][0] if finding["excerpts"] else ""
            print(f"    - {finding['rule_id']} {ids} | {excerpt!r} | {finding['criterion']}")
            print(f"      建议：{finding['action']}")


def build_payload(
    source_path: str,
    subject_id: str,
    memories: Sequence[MemoryRow],
    plugin: PluginIndex | None,
    plugin_path: str,
    plugin_status: str,
) -> dict[str, Any]:
    result = audit(memories, plugin)
    return {
        "source_db": source_path,
        "plugin_db": plugin_path,
        "plugin_status": plugin_status,
        "subject_id": subject_id,
        "semantic_total": result["semantic_total"],
        "episodic_total": result["episodic_total"],
        "counts": result["counts"],
        "findings": {
            key: [finding.as_dict() for finding in value]
            for key, value in result["findings"].items()
        },
        "provenance_summary": result["provenance_summary"],
        "rules": _rule_table(),
        "counting_sql": counting_sql(subject_id),
    }


def _write_json(path: str, payload: dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    Path(path).write_text(text + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="S3-25 L0 画像只读审计")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", help="Core 库路径（只读打开）")
    source.add_argument("--input", help="l0_profile.jsonl 路径（样本模式）")
    parser.add_argument("--json", default="", help="把结果写到该 JSON 文件")
    parser.add_argument("--plugin", default="", help="plugin_l0.jsonl 路径（样本模式）")
    parser.add_argument("--plugin-db", default=DEFAULT_PLUGIN_DB, help="插件库路径（只读打开）")
    parser.add_argument("--subject-id", default=DEFAULT_SUBJECT_ID, help=DEFAULT_SUBJECT_ID_HELP)
    args = parser.parse_args(argv)

    source_path = str(args.db or args.input)
    if not Path(source_path).is_file():
        payload = {
            "source_db": source_path,
            "status": "SOURCE_MISSING",
            "message": "输入不存在；未打开任何数据库，也未产生查询结果。",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if args.json:
            _write_json(args.json, payload)
        return 2

    plugin_path = str(args.plugin or args.plugin_db)
    plugin, plugin_status = _load_plugin(plugin_path)

    if args.input:
        try:
            memories = load_l0_jsonl(args.input, args.subject_id)
        except (OSError, ValueError) as exc:
            payload = {"source_db": source_path, "status": "INPUT_ERROR", "message": str(exc)}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            if args.json:
                _write_json(args.json, payload)
            return 1
    else:
        try:
            conn = connect_ro(args.db)
        except sqlite3.Error as exc:
            payload = {"source_db": source_path, "status": "OPEN_ERROR", "message": str(exc)}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            if args.json:
                _write_json(args.json, payload)
            return 1
        try:
            memories = load_memories(conn, args.subject_id)
        finally:
            conn.close()

    payload = build_payload(
        source_path, args.subject_id, memories, plugin, plugin_path, plugin_status
    )
    payload["status"] = "OK"
    if not memories:
        payload["warning"] = (
            "查不到任何记忆：先怀疑 subject_id 是否传错（默认 100000000）。"
        )
    print_summary(payload)
    if args.json:
        _write_json(args.json, payload)
    return 0


def _load_plugin(path: str) -> tuple[PluginIndex | None, str]:
    if not path or not Path(path).is_file():
        return None, "PLUGIN_MISSING"
    if path.lower().endswith(".jsonl"):
        try:
            return load_plugin_jsonl(path), "OK"
        except (OSError, ValueError) as exc:
            return None, f"PLUGIN_INPUT_ERROR: {exc}"
    try:
        conn = connect_ro(path)
    except sqlite3.Error as exc:
        return None, f"PLUGIN_DB_ERROR: {exc}"
    try:
        index = load_plugin_index(conn)
    finally:
        conn.close()
    return index, "OK" if index is not None else "PLUGIN_TABLE_MISSING"


if __name__ == "__main__":
    sys.exit(main())
