"""Slot 支持原型 v2：多字段问法逐字段判定，缺一项不再算全对。

v1 的漏洞：一个问句里问了两件事（几号开始、谁带队），只要有一件事有证据就判
``SUPPORTED``，「答一半」被记成全对。v2 把问句拆成多个字段，逐字段找证据，再按
下面规则聚合：

* 全部字段都有证据 → ``SUPPORTED``
* 有字段有证据、有字段没有（缺失或字段类型未覆盖）→ ``PARTIAL``，并标出缺哪个
* 认出了字段但全都没有证据 → ``INSUFFICIENT``
* 一个字段都没认出来 → ``UNRECOGNIZED``

字段覆盖：时间、时长、地点编号。其余字段（人、原因、次数……）识别为「字段已问、
类型未覆盖」，单独记在 ``unsupported``，与「类型支持但没证据」的 ``missing`` 分开。

时间字段还带角色（v2.2）：``start`` / ``end`` / ``clock`` / ``date`` / ``when``。
单点时间能满足「开始」，不能满足「结束」；纯日期能满足「哪天」，不能满足「几点」。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from cyrene_mind.domain.models import RecallHit


class SlotVerdict(StrEnum):
    SUPPORTED = "supported"
    PARTIAL = "partial"
    INSUFFICIENT = "insufficient"
    UNRECOGNIZED = "unrecognized"


_ROLE_MARKERS = (
    (re.compile(r"(几点结束|结束|到几点|几点散|散会)"), "end"),
    (re.compile(r"(几号|哪天|什么日子|日期)"), "date"),
    (re.compile(r"(几点开始|什么时候开始|几点开|开始|从几点)"), "start"),
)


class SlotKind(StrEnum):
    TIME = "time"
    LOCATION = "location"
    DURATION = "duration"
    LOCATION_NUMBER = "location_number"


_TIME_QUESTION = re.compile(r"(几点|什么时候|啥时候|什么时间|几时|何时)")
_DURATION_QUESTION = re.compile(r"(多久|多长时间|耗时|几秒)")
_LOCATION_QUESTION = re.compile(r"(几号楼|几楼|哪个楼|哪栋楼|几号房|几号室|哪个教室|几号教室)")
# 问「在哪」「地点」是地点类字段，但值可以是地名 + 楼号 + 房间号，放宽到带楼/室/馆/院/厅
_LOCATION_TEXT_QUESTION = re.compile(r"(在哪|哪里|哪儿|什么地方|哪个地方|地点)")
_PERSON_QUESTION = re.compile(r"(谁|叫什么|姓名|老师是|负责人是)")
_REASON_QUESTION = re.compile(r"(为什么|为啥|什么原因|原因)")
_COUNT_QUESTION = re.compile(r"(几次|多少次|几个|多少次)")

_TIME_VALUE = re.compile(
    r"(\d{1,2}[:：]\d{2})|(\d{1,2}\s*点(\s*\d{1,2}\s*分)?)"
)
_DATE_VALUE = re.compile(r"(\d{1,2}\s*月\s*\d{1,2}\s*日)|(\d{1,2}\s*月\s*\d{1,2}\s*号)")
# 区间写法（8:30-12:00 / 8:30 到 12:00），区间同时支持「开始」与「结束」两种角色
_TIME_RANGE = re.compile(
    r"\d{1,2}[:：]\d{2}\s*(?:-|–|~|至|到)\s*\d{1,2}[:：]\d{2}"
    r"|\d{1,2}\s*点\s*(?:到|至|-)\s*\d{1,2}\s*点"
)
_END_MARKER = re.compile(r"(结束|到几点|几点散|散会|收尾)")
# 写了「结束」但没说钟点：结束时间待定、另行通知之类，不能拿附近的开始时间顶替
_END_PENDING = re.compile(r"(待定|未定|另行通知|待通知|待确认|不确定)")
_START_MARKER = re.compile(r"(开始|开讲|开场|集合)")
_DURATION_VALUE = re.compile(r"(\d+\s*(秒|分钟|分|小时|天|毫秒))")
_LOCATION_NUMBER_VALUE = re.compile(
    r"(\d{1,3}\s*号楼)|(\d{1,3}\s*号(楼|室|房))|([A-Za-z]?\d{2,4}\s*教室)"
)
_LOCATION_TEXT_VALUE = re.compile(
    r"(\d{1,3}\s*号楼)|(\d{1,3}\s*号(楼|室|房))|([A-Za-z]?\d{2,4}\s*教室)"
    r"|([\u4e00-\u9fff]{1,6}(楼|馆|院|厅|教室))"
)

_EARLIEST = re.compile(r"(最早|第一次|最初|头一次|先前|之前那次)")
_LATEST = re.compile(r"(最近|最新|最后一次|上一次|上次|这回|这次)")

_NOISE_PREFIX = re.compile(r"^(请问|想问|我想问|帮我|麻烦|那个|关于|对了|所以|那|然后|另外)")
_TIME_WORDS = re.compile(r"(上午|下午|中午|晚上|早上|今天|明天|昨天|那天|当时|平时|一般|通常|现在|目前|当前)")
_GENERIC_NOUNS = re.compile(r"(地点|时间|时候|信息|内容|具体情况|具体|大概|确切)")
_LIMIT_WORDS = re.compile(r"(最早|最近|最新|第一次|最后一次|头一次|上一次|一次|上次|下次|那次)")
_LEAD_SPLIT = re.compile(r"(在|于|给|把|和|跟|向|从|吗|呢|啊|，|,|、|？|\?|\s)")

_CLAUSE_BREAK = re.compile(r"[、，,；;？?]|并且|还有|以及")


def _clause_index(text: str, pos: int) -> int:
    return len(_CLAUSE_BREAK.findall(text[:pos]))


_CLAUSE_SPLIT = re.compile(r"[、，,；;？?]|并且|还有|以及")

_DATE_QUESTION = re.compile(r"(几号(?![楼室房车线])|哪天|什么日子|哪个日期)")

_QUESTION_PATTERNS: tuple[tuple[re.Pattern[str], SlotKind], ...] = (
    (_LOCATION_QUESTION, SlotKind.LOCATION_NUMBER),
    (_LOCATION_TEXT_QUESTION, SlotKind.LOCATION),
    (_DURATION_QUESTION, SlotKind.DURATION),
    (_DATE_QUESTION, SlotKind.TIME),
    (_TIME_QUESTION, SlotKind.TIME),
)

# 问法字本身决定默认角色：几点=钟点，什么时候=不限（日期也行）
_CLOCK_WORDS = {"几点", "几时", "何时"}
_WHEN_WORDS = {"什么时候", "啥时候", "什么时间"}
_DATE_WORDS = {"几号", "哪天", "什么日子", "哪个日期"}
_UNSUPPORTED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (_PERSON_QUESTION, "person"),
    (_REASON_QUESTION, "reason"),
    (_COUNT_QUESTION, "count"),
)


@dataclass(frozen=True)
class FieldQuery:
    kind: SlotKind | None  # None 表示字段已问但类型未覆盖
    label: str  # 角色化字段名：time_start / time_end / time_clock / time_date / time_when / duration / location_number / person ...
    entities: tuple[str, ...]
    temporal_limit: str | None
    raw: str
    role: str = "any"  # 时间字段的角色：start / end / date / any


@dataclass(frozen=True)
class FieldEvidence:
    label: str
    rank: int
    evidence_id: str


@dataclass(frozen=True)
class SlotDecision:
    verdict: SlotVerdict
    queries: tuple[FieldQuery, ...] = field(default_factory=tuple)
    supported: tuple[FieldEvidence, ...] = field(default_factory=tuple)
    missing: tuple[str, ...] = field(default_factory=tuple)  # 类型支持、但 Top-K 内没有证据
    unsupported: tuple[str, ...] = field(default_factory=tuple)  # 已问、但本版本不判该字段
    reason: str = ""

    @property
    def query(self) -> FieldQuery:
        return self.queries[0]

    @property
    def evidence_rank(self) -> int | None:
        return self.supported[0].rank if self.supported else None

    @property
    def evidence_id(self) -> str | None:
        return self.supported[0].evidence_id if self.supported else None


def _entities_before(text: str) -> tuple[str, ...]:
    lead = _NOISE_PREFIX.sub("", text)
    lead = _TIME_WORDS.sub("", lead)
    lead = _LIMIT_WORDS.sub("", lead)
    lead = _GENERIC_NOUNS.sub("", lead)
    tokens: list[str] = []
    for segment in _LEAD_SPLIT.split(lead):
        tokens.extend(re.findall(r"[A-Za-z][A-Za-z0-9_.-]{1,}|[\u4e00-\u9fff]{2,4}", segment))
    return tuple(tokens[:2])


def parse_question(question: str) -> tuple[FieldQuery, ...]:
    """把问句拆成若干字段查询；一个字段都没有则返回空元组。"""
    text = question.strip()
    if not text:
        return ()

    limit = None
    if _EARLIEST.search(text):
        limit = "earliest"
    elif _LATEST.search(text):
        limit = "latest"

    found: list[FieldQuery] = []
    seen: set[tuple[str, int]] = set()
    spans: list[tuple[int, int]] = []
    _positions: dict[int, int] = {}

    first_match = None
    for pattern, _ in (*_QUESTION_PATTERNS, *_UNSUPPORTED_PATTERNS):
        match = pattern.search(text)
        if match and (first_match is None or match.start() < first_match):
            first_match = match.start()
    primary = _entities_before(text[: first_match]) if first_match is not None else ()

    for pattern, kind in _QUESTION_PATTERNS:
        for match in pattern.finditer(text):
            key = (kind.value, match.start())
            if key in seen:
                continue
            if any(match.start() < end and match.end() > start for start, end in spans):
                continue  # 被更具体的字段问法覆盖（如「几号楼」先于「地点」）
            seen.add(key)
            spans.append((match.start(), match.end()))
            clause = _CLAUSE_SPLIT.split(text[: match.start()])[-1]
            role = "any"
            if kind is SlotKind.TIME:
                head = match.group(1)
                if head in _CLOCK_WORDS:
                    role = "clock"
                elif head in _WHEN_WORDS:
                    role = "when"
                elif head in _DATE_WORDS:
                    role = "date"
                # 只看紧挨着问法字的位置，避免把另一小句的「结束」认到自己头上
                for window in (
                    text[match.end() : match.end() + 4],
                    text[max(0, match.start() - 6) : match.start()],
                ):
                    hit_role = None
                    for pattern, candidate in _ROLE_MARKERS:
                        if pattern.search(window):
                            hit_role = candidate
                            break
                    if hit_role:
                        role = hit_role
                        break
            label = f"time_{role}" if kind is SlotKind.TIME else kind.value
            _new = FieldQuery(
                    kind=kind,
                    label=label,
                    role=role,
                    entities=_entities_before(clause) or primary,
                    temporal_limit=limit,
                    raw=clause + match.group(1),
                )
            _positions[id(_new)] = match.start()
            found.append(_new)

    for pattern, label in _UNSUPPORTED_PATTERNS:
        match = pattern.search(text)
        if match is not None and not any(q.label == label for q in found):
            hit_pos = match.start()
            clause = _CLAUSE_SPLIT.split(text[:hit_pos])[-1]
            _new = FieldQuery(
                kind=None,
                label=label,
                entities=_entities_before(clause) or primary,
                temporal_limit=limit,
                raw=clause,
            )
            _positions[id(_new)] = hit_pos
            found.append(_new)

    # 同一句里问了具体楼号时，泛化的「地点」字段是重复的，丢掉
    if any(q.kind is SlotKind.LOCATION_NUMBER for q in found):
        found = [q for q in found if q.kind is not SlotKind.LOCATION]

    # 按问句里的出现顺序排列；同一小句里同类型的重复问法（「地点」+「在哪」）只留一次
    found.sort(key=lambda q: _positions[id(q)])
    deduped: list[tuple[int, FieldQuery]] = []
    for query in found:
        pos = _positions[id(query)]
        clause = _clause_index(text, pos)
        if any(kept_clause == clause and kept.kind is query.kind for kept_clause, kept in deduped):
            continue
        deduped.append((clause, query))
    return tuple(query for _, query in deduped)


def _time_role_present(role: str, content: str) -> bool:
    """时间字段按角色判值：开始 / 结束 / 日期 / 不限。

    单点时间（16:00）能满足「开始」，不满足「结束」；区间（8:30-12:00）两端都能
    满足；纯日期（10月29日）只满足日期角色，不能当作「几点」。
    """
    if role == "date":
        return _DATE_VALUE.search(content) is not None
    if role == "clock":
        return _TIME_RANGE.search(content) is not None or _TIME_VALUE.search(content) is not None
    if role == "when":
        return (
            _TIME_RANGE.search(content) is not None
            or _TIME_VALUE.search(content) is not None
            or _DATE_VALUE.search(content) is not None
        )
    if role == "end":
        if _TIME_RANGE.search(content):
            return True
        for marker in _END_MARKER.finditer(content):
            after = content[marker.end() : marker.end() + 8]
            if _END_PENDING.search(after):
                continue  # 明确说了结束时间没定
            if _TIME_VALUE.search(after):
                return True
            before = content[max(0, marker.start() - 10) : marker.start()]
            # 结束前紧邻的钟点必须是「结束」自己的，中间不能隔着开始标记
            if _START_MARKER.search(before):
                continue
            if _TIME_VALUE.search(before):
                return True
        return False
    if role == "start":
        # 开始时间必须是钟点或区间，日期不能顶替
        return _TIME_RANGE.search(content) is not None or _TIME_VALUE.search(content) is not None
    if _TIME_RANGE.search(content) or _TIME_VALUE.search(content):
        return True
    # 只有「不限」「什么时候」这类角色才接受纯日期
    return role in ("any", "when") and _DATE_VALUE.search(content) is not None


def _value_present(kind: SlotKind, content: str, role: str = "any") -> bool:
    if kind is SlotKind.TIME:
        return _time_role_present(role, content)
    if kind is SlotKind.DURATION:
        return _DURATION_VALUE.search(content) is not None
    if kind is SlotKind.LOCATION:
        return _LOCATION_TEXT_VALUE.search(content) is not None
    return _LOCATION_NUMBER_VALUE.search(content) is not None


def _entity_present(entities: Sequence[str], content: str) -> bool:
    """对象匹配允许两字级别的字面近似（「志愿活动」对「志愿服务」）。"""
    if not entities:
        return True
    for entity in entities:
        if entity in content:
            return True
        grams = {entity[i : i + 2] for i in range(len(entity) - 1)}
        if grams and any(gram in content for gram in grams):
            return True
    return False


def _evidence_for(
    kind: SlotKind, role: str, label: str, entities: Sequence[str], hits: Iterable[RecallHit]
) -> FieldEvidence | None:
    for rank, hit in enumerate(hits, start=1):
        content = hit.memory.content
        if _entity_present(entities, content) and _value_present(kind, content, role):
            return FieldEvidence(label=label, rank=rank, evidence_id=hit.memory.record_id)
    return None


def decide(question: str, hits: Iterable[RecallHit]) -> SlotDecision:
    """逐字段找证据并聚合。``hits`` 按排名顺序，需带 ``memory.content`` / ``memory.record_id``。"""
    queries = parse_question(question)
    if not queries:
        return SlotDecision(SlotVerdict.UNRECOGNIZED, reason="未识别所问字段")

    materialised = list(hits)
    # 多字段问句才要求每个字段都能定位到对象；单字段短问的整句本身即主题
    strict_entity = len(queries) > 1
    supported: list[FieldEvidence] = []
    missing: list[str] = []
    unsupported: list[str] = []

    for query in queries:
        if query.kind is None:
            unsupported.append(query.label)
            continue
        if strict_entity and not query.entities:
            # 问句里定位不到对象时，宁可判缺失，也不拿任意记录的字段值充数
            missing.append(query.label)
            continue
        evidence = _evidence_for(
            query.kind, query.role, query.label, query.entities, materialised
        )
        if evidence is None:
            missing.append(query.label)
        else:
            supported.append(evidence)

    if supported and not missing and not unsupported:
        verdict = SlotVerdict.SUPPORTED
        reason = "全部字段均有证据"
    elif supported:
        verdict = SlotVerdict.PARTIAL
        parts = []
        if missing:
            parts.append("证据缺失：" + "、".join(missing))
        if unsupported:
            parts.append("本版本不判：" + "、".join(unsupported))
        reason = "；".join(parts)
    elif any(q.kind is not None for q in queries):
        verdict = SlotVerdict.INSUFFICIENT
        reason = "已识别字段均无证据"
    else:
        verdict = SlotVerdict.UNRECOGNIZED
        reason = "字段类型未覆盖"

    return SlotDecision(
        verdict=verdict,
        queries=queries,
        supported=tuple(supported),
        missing=tuple(missing),
        unsupported=tuple(unsupported),
        reason=reason,
    )


def find_candidates(question: str, hits: Iterable[RecallHit]) -> tuple[str, ...]:
    """返回「对象与字段都成立」的候选记录 ID，按召回顺序。

    只做过滤，不排序、不选一——澄清候选、后续时序选择都从这里取。对象或字段
    不成立的一律不进候选，避免把无关记录算进澄清选项。
    """
    queries = [q for q in parse_question(question) if q.kind is not None and q.entities]
    if not queries:
        return ()
    materialised = list(hits)
    picked: list[str] = []
    for hit in materialised:
        content = hit.memory.content
        for query in queries:
            kind = query.kind
            if kind is None:
                continue
            if _entity_present(query.entities, content) and _value_present(
                kind, content, query.role
            ):
                picked.append(hit.memory.record_id)
                break
    return tuple(picked)


__all__ = [
    "find_candidates",
    "FieldEvidence",
    "FieldQuery",
    "SlotDecision",
    "SlotKind",
    "SlotVerdict",
    "decide",
    "parse_question",
]
