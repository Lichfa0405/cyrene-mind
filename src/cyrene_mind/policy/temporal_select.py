"""时序选择：在候选里决定「给哪条、澄清、还是留白」。

口径（与 TEMPORAL-CLARIFY-DEFINITION.md 一致）：

* 「最早」「最近 / 上一次」只按**事件时间**判断。没有事件时间就不推断先后，
  交给 insufficient，而不是拿写入时间顶替。
* 「最近 / 上一次」严格早于参照时刻；候选全在未来时不选任何一条。
* 纠正链只在同一对象、同一字段的候选内生效；问「现在」时优先走生效关系，
  即使记录本身也带事件时间。
* 逐字段保留状态：有时间字段答得出、其他字段未覆盖时是 `partial`，不是 `supported`。
* 澄清候选最多三条，带证据 ID、事件时间与摘要。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from cyrene_mind.domain.models import MemoryRecord, RecallHit
from cyrene_mind.policy.slot_support import (
    FieldQuery,
    SlotKind,
    _time_role_present,
    _value_present,
    parse_question,
)

_TIME_KINDS = (SlotKind.TIME, SlotKind.LOCATION, SlotKind.LOCATION_NUMBER)
_QUALIFIERS = {
    "上午": (0, 12),
    "中午": (11, 14),
    "下午": (12, 18),
    "晚上": (17, 24),
}
_CURRENT_WORDS = ("现在", "目前", "当前", "如今")
_FILLER = re.compile(r"什么时候|什么时间|几点|几号|哪天|在哪|哪里|地点|是什么|多少|请问|帮我|查一下")
_TIME_TEXT = re.compile(r"\d{1,2}\s*[:：]\s*\d{2}|\d{1,2}\s*月\s*\d{1,2}|\d{1,2}\s*[点时]|上午|中午|下午|晚上")
# 地点值：必须有可指认的场所，不能只因为正文出现「在」就算有地点
_VENUE = r"(教学楼|教室|阶梯教室|实验楼|实验室|图书馆|体育馆|体育场|食堂|宿舍楼|宿舍|会议室|报告厅|礼堂|北门|南门|东门|西门|校区|楼|层)"
_PLACE_VALUE = re.compile(
    r"教[东南西北中](\s*\d{1,4})?"        # 教西 / 教西 201
    r"|[\u4e00-\u9fff]{2,4}学院楼(集合)?"   # 动能学院楼集合
    r"|(集合点?|地点)\s*[在是为：:]?\s*[\u4e00-\u9fff]{2,10}"
    r"|\d{1,2}\s*号楼(\s*\d{1,4})?"      # 21 号楼 / 21 号楼 305
    r"|\d{1,3}\s*室"                      # 305 室
    r"|教[东南西北]\s*[一二三四五六]?\s*楼"  # 教西二楼
    r"|(在|地点[是为：:]?|集合点[在是])\s*[^，,。；;]{0,10}" + _VENUE
)
TOPIC_MIN = 0.75
TOPIC_WITH_ENTITY = 0.05
TOPIC_RELATIVE = 0.90  # 只有接近最佳候选重合度的记录，才算「同样可成立」
TOPIC_APPROX_ENTITY = 0.35  # 只靠二元组近似命中实体时，主题必须更贴，避免「班级通知」蹭到「班级群通知」
MAX_OPTIONS = 3


@dataclass(frozen=True)
class TemporalOption:
    evidence_id: str
    event_time: str | None
    summary: str
    rank: int


@dataclass(frozen=True)
class TemporalDecision:
    verdict: str  # supported / partial / clarify / insufficient / unrecognized
    evidence_ids: tuple[str, ...] = field(default_factory=tuple)
    options: tuple[TemporalOption, ...] = field(default_factory=tuple)
    missing: tuple[str, ...] = field(default_factory=tuple)
    unsupported: tuple[str, ...] = field(default_factory=tuple)
    reason: str = ""


_EPOCH = re.compile(r"^\d{10}(?:\.\d+)?$|^\d{13}$")


def _parse_time(raw: object) -> datetime | None:
    """统一时间入口：ISO 文本与数字 epoch（秒 / 毫秒）都认。

    值校验与日期、时段、「最近」选择必须走同一条解析，否则会出现
    「值校验通过、排序时当成没有时间」的错位。
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        stamp = float(raw)
    else:
        text = str(raw).strip()
        if _EPOCH.match(text):
            stamp = float(text)
        else:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    if stamp > 1e12:  # 毫秒
        stamp /= 1000.0
    try:
        return datetime.fromtimestamp(stamp, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _event_time(record: MemoryRecord) -> datetime | None:
    return _parse_time((record.metadata or {}).get("event_time"))


def _qualifier_hours(raw: str) -> tuple[int, int] | None:
    for word, hours in _QUALIFIERS.items():
        if word in raw:
            return hours
    return None


def _summary(record: MemoryRecord, limit: int = 24) -> str:
    text = " ".join(record.content.split())
    return text[:limit] + ("…" if len(text) > limit else "")


def _option(hit: RecallHit, rank: int) -> TemporalOption:
    record = hit.memory
    event = _event_time(record)
    return TemporalOption(
        evidence_id=record.record_id,
        event_time=event.isoformat() if event else None,
        summary=_summary(record),
        rank=rank,
    )


def _bigrams(text: str) -> set[str]:
    clean = re.sub(r"[^\w\u4e00-\u9fff]", "", text)
    return {clean[i:i + 2] for i in range(len(clean) - 1)}


def _entity_strength(entities: Sequence[str], content: str) -> str | None:
    """实体命中的强度：整词出现是 exact，只靠二元组近似是 approx。

    近似命中容易把同主题的记录蹭进来（「班级通知」对上「班级群通知」），
    这类候选必须用更高的主题重合度才放行。
    """
    if not entities:
        return None
    exact = any(entity in content for entity in entities if len(entity) >= 2)
    if exact:
        return "exact"
    approx = False
    for entity in entities:
        grams = {entity[i : i + 2] for i in range(len(entity) - 1)}
        if grams and any(gram in content for gram in grams):
            approx = True
    return "approx" if approx else None


def _topic_overlap(question: str, content: str) -> float:
    """对象匹配：问句去掉问法词后与正文的字符二元组重合度。"""
    core = _FILLER.sub(" ", question)
    query_grams = _bigrams(core)
    if not query_grams:
        return 0.0
    return len(query_grams & _bigrams(content)) / len(query_grams)


def _has_time_value(record: MemoryRecord) -> bool:
    if _event_time(record) is not None:
        return True
    return bool(_TIME_TEXT.search(record.content))


_PLACE_PENDING = re.compile(r"(待定|另行通知|未定|按实际填写|留空|自填|另约|待通知)")
# 问「几号楼 / 哪栋楼」时只认带号数的楼号；教室号（301 教室）不能顶替整栋楼。
_BUILDING_ASK = re.compile(r"(几号楼|哪个楼|哪栋楼)")
_BUILDING_VALUE = re.compile(r"\d{1,3}\s*号楼")
# 楼号被取消 / 作废后不再是当前值：只看楼号所在分句里的否定标记。
_BUILDING_CANCELLED = re.compile(r"(取消|作废|撤销|废止|停用|不再使用|不再)")
_CLAUSE_BREAK = re.compile(r"[，,。；;！!？?\n]")


def _clause_at(text: str, index: int) -> str:
    """取 index 所在分句：否定标记不能跨分句牵连别的楼号。"""
    start = 0
    for match in _CLAUSE_BREAK.finditer(text):
        if match.start() >= index:
            return text[start : match.start()]
        start = match.end()
    return text[start:]


def _has_building_value(record: MemoryRecord) -> bool:
    """楼号值：至少要有一个没被取消 / 作废的楼号。"""
    text = record.content
    for match in _BUILDING_VALUE.finditer(text):
        if _BUILDING_CANCELLED.search(_clause_at(text, match.start())) is None:
            return True
    return False


def _has_place_value(record: MemoryRecord) -> bool:
    """地点值必须能指认到场；写了「地点按实际填写 / 另行通知」等于没有。"""
    text = record.content
    match = _PLACE_VALUE.search(text)
    if match is None:
        return False
    window = text[max(0, match.start() - 8) : match.end() + 14]
    return _PLACE_PENDING.search(window) is None


def _explicit_date(question: str) -> tuple[int, int] | None:
    match = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", question)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def _has_time_for_role(record: MemoryRecord, role: str) -> bool:
    """时间值按角色校验：复用 slot_support 的正文角色判定，元数据也按角色取。

    正文写了「结束时间待定」时，附近的开始钟点不能顶替结束时间；
    只出现「开始」两个字但没有钟点，也不算有开始时间。
    """
    meta = record.metadata or {}
    if role == "end":
        if _parse_time(meta.get("time_end")) is not None:
            return True
        return _time_role_present("end", record.content)
    if role == "start":
        if _parse_time(meta.get("time_start")) is not None or _event_time(record) is not None:
            return True
        return _time_role_present("start", record.content)
    if _event_time(record) is not None:
        return True
    return _time_role_present(role, record.content)


def _field_candidates(
    query: FieldQuery,
    hits: Sequence[RecallHit],
    explicit_date: tuple[int, int] | None = None,
    question: str = "",
    allow_superseded: bool = False,
    reference: datetime | None = None,
) -> list[tuple[int, RecallHit]]:
    """返回通过全部限定（状态 / 值 / 角色 / 对象 / 日期 / 时段）的候选，再按主题重合度截断。

    分数与候选必须同步收集：只在通过日期与时段限定的候选里算最高分。
    """
    hours = _qualifier_hours(query.raw)
    survivors: list[tuple[float, int, RecallHit]] = []
    for rank, hit in enumerate(hits, start=1):
        record = hit.memory
        # 候选过滤：已被纠正覆盖的记录不再单独参选（除非问「最早」或「现在」，需要链上的旧值）
        if record.superseded_by and not allow_superseded:
            continue
        kind = query.kind
        if kind is None:
            continue
        if kind is SlotKind.TIME:
            if not _has_time_for_role(record, query.role):
                continue
        elif kind is SlotKind.LOCATION:
            if not _has_place_value(record):
                continue
        elif kind is SlotKind.LOCATION_NUMBER:
            if _BUILDING_ASK.search(query.raw):
                if not _has_building_value(record):
                    continue
            elif not _value_present(kind, record.content, query.role):
                continue
        elif not _value_present(kind, record.content, query.role):
            continue
        # 对象匹配：主题高度重合，或整词命中，或近似命中配上更高的主题重合
        overlap = _topic_overlap(question or query.raw, record.content)
        strength = _entity_strength(query.entities, record.content)
        if overlap < TOPIC_MIN:
            if strength == "exact" and overlap >= TOPIC_WITH_ENTITY:
                pass
            elif strength == "approx" and overlap >= TOPIC_APPROX_ENTITY:
                pass
            else:
                continue
        # 日期与时段一律在参照时刻的时区里比较，epoch 记录才不会差出八小时
        local = None
        event = _event_time(record)
        if event is not None and reference is not None:
            local = event.astimezone(reference.tzinfo)
        elif event is not None:
            local = event
        if explicit_date is not None:
            token = f"{explicit_date[0]}月{explicit_date[1]}日"
            if not ((local is not None and (local.month, local.day) == explicit_date) or token in record.content):
                continue
        if hours is not None:
            if local is None or not hours[0] <= local.hour < hours[1]:
                continue
        survivors.append((overlap, rank, hit))
    if not survivors:
        return []
    best = max(score for score, _, _ in survivors)
    kept = [(rank, hit) for score, rank, hit in survivors if score >= best * TOPIC_RELATIVE]
    return kept


def _event_key(item: tuple[int, RecallHit]) -> datetime:
    event = _event_time(item[1].memory)
    assert event is not None
    return event


def _apply_chain(
    query: FieldQuery,
    candidates: Sequence[tuple[int, RecallHit]],
    is_current: bool,
    reference: datetime,
) -> tuple[str, list[RecallHit]] | None:
    """纠正链：只在同一对象/字段的候选内，用 superseded_by 找旧值与当前值。"""
    olds = [(rank, hit) for rank, hit in candidates if hit.memory.superseded_by]
    if not olds:
        return None
    targets = {hit.memory.superseded_by for _, hit in olds}
    news = [(rank, hit) for rank, hit in candidates if hit.memory.record_id in targets]
    if not news:
        return None
    if is_current:
        # 只有链尾才算当前值：已被继续纠正的中间值不能和新值一起当候选。
        tips = [(rank, hit) for rank, hit in news if hit.memory.superseded_by is None]
        if len(tips) == 1:
            return "supported", [tips[0][1]]
        if len(tips) > 1:
            return "clarify", [hit for _, hit in tips]
        return "insufficient", []
    if query.temporal_limit == "earliest":
        oldest = sorted(olds, key=lambda item: (item[1].memory.created_at, item[0]))[0]
        return "supported", [oldest[1]]
    return None


def _pick(
    query: FieldQuery,
    hits: Sequence[RecallHit],
    reference: datetime,
    is_current: bool,
    explicit_date: tuple[int, int] | None = None,
    question: str = "",
) -> tuple[str, list[RecallHit]]:
    allow_superseded = is_current or query.temporal_limit == "earliest"
    candidates = _field_candidates(query, hits, explicit_date, question, allow_superseded, reference)
    if not candidates:
        return "insufficient", []

    chained = _apply_chain(query, candidates, is_current, reference)
    if chained is not None:
        return chained

    timed = [(rank, hit) for rank, hit in candidates if _event_time(hit.memory) is not None]

    if query.temporal_limit == "earliest":
        if timed:
            timed.sort(key=lambda item: (_event_key(item), item[0]))
            return "supported", [timed[0][1]]
        return "insufficient", []

    if query.temporal_limit == "latest":
        eligible = [item for item in timed if _event_key(item) < reference]
        if not eligible:
            return "insufficient", []  # 全部晚于参照时刻：不推断、不将就
        eligible.sort(key=lambda item: (_event_key(item), -item[0]), reverse=True)
        return "supported", [eligible[0][1]]

    if timed:
        eligible = [item for item in timed if _event_key(item) <= reference]
        if len(eligible) == 1:
            return "supported", [eligible[0][1]]
        if len(eligible) > 1:
            eligible.sort(key=lambda item: (_event_key(item), item[0]))
            return "clarify", [hit for _, hit in eligible]
        return "insufficient", []

    if len(candidates) == 1:
        return "supported", [candidates[0][1]]
    return "clarify", [hit for _, hit in candidates]


def select(
    question: str, hits: Iterable[RecallHit], reference_time: datetime
) -> TemporalDecision:
    queries = parse_question(question)
    temporal_queries = [q for q in queries if q.kind in _TIME_KINDS]
    if not temporal_queries and not queries:
        return TemporalDecision("unrecognized", reason="未识别所问字段")
    if not temporal_queries:
        return TemporalDecision("unrecognized", reason="未识别时间/地点字段")

    materialised = list(hits)
    explicit_date = _explicit_date(question)
    is_current = any(word in question for word in _CURRENT_WORDS)
    supported_ids: list[str] = []
    options: list[TemporalOption] = []
    missing: list[str] = [q.label for q in queries if q.kind is None]
    unsupported = list(missing)
    temporal_missing: list[str] = []

    for query in temporal_queries:
        status, chosen = _pick(query, materialised, reference_time, is_current, explicit_date, question)
        if status == "supported":
            supported_ids.append(chosen[0].memory.record_id)
        elif status == "clarify":
            for hit in chosen:
                options.append(_option(hit, materialised.index(hit) + 1))
        else:
            # 多字段问句逐项保留状态：一个字段无证据不能抹掉其他字段的引用。
            missing.append(query.label)
            temporal_missing.append(query.label)

    if options:
        options.sort(key=lambda option: (option.event_time or "", option.rank))
        return TemporalDecision(
            "clarify",
            options=tuple(options[:MAX_OPTIONS]),
            missing=tuple(missing),
            unsupported=tuple(unsupported),
            reason="多个候选均可成立",
        )

    if missing:
        if supported_ids:
            return TemporalDecision(
                "partial",
                evidence_ids=tuple(supported_ids),
                missing=tuple(missing),
                unsupported=tuple(unsupported),
                reason="部分字段未答",
            )
        reason = (
            f"字段 {temporal_missing[0]} 无证据"
            if len(temporal_missing) == 1
            else "已识别字段均无证据"
        )
        return TemporalDecision(
            "insufficient",
            missing=tuple(missing),
            unsupported=tuple(unsupported),
            reason=reason,
        )

    return TemporalDecision("supported", evidence_ids=tuple(supported_ids), reason="唯一适用证据")


__all__ = ["MAX_OPTIONS", "TemporalDecision", "TemporalOption", "select"]
