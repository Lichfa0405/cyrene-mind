"""EXP-05 数据结构与输入校验（仅标准库）。

输入是「合成会话特征」而不是聊天原文：所有字段都由调用方从脱敏/合成数据中提取。
本模块不读文件、不联网、不读系统时钟，便于离线复现。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

SCHEMA_VERSION = "exp05.wake_judge.features.v1"
JUDGEMENT_SCHEMA_VERSION = "exp05.wake_judge.judgement.v1"

# 四类建议的稳定代码与中文标签。代码用于下游接线，标签用于展示。
HELP_NOW = "help_now"
DEFER_REVIEW = "defer_review"
CONTINUE_CHAT = "continue_chat"
INSUFFICIENT = "insufficient_evidence"

ACTIONS = (HELP_NOW, DEFER_REVIEW, CONTINUE_CHAT, INSUFFICIENT)
ACTION_LABELS = {
    HELP_NOW: "立即求助",
    DEFER_REVIEW: "延期复盘",
    CONTINUE_CHAT: "继续普通聊天",
    INSUFFICIENT: "证据不足",
}

# 关键词语境的枚举：只有 user_request 且 directed_at_assistant 才可能算作真实求助。
KEYWORD_CONTEXTS = (
    "user_request",
    "quote",
    "task_brief",
    "third_party",
    "history_log",
    "unknown",
)
FRUSTRATION_LEVELS = ("none", "mild", "high")

# 主题：主样本 7 类 + 控制变量对照 1 类 + 独立挑战集 8 类。
MAIN_TOPICS = (
    "long_task_brief",
    "question",
    "repeated_failure",
    "history_trace",
    "casual_chat",
    "real_help",
    "keyword_context",
)
CONTROL_TOPICS = ("keyword_control",)
CHALLENGE_TOPICS = (
    "indirect_help",
    "negated_help",
    "third_party_experience",
    "resolved_failure",
    "urgent_long_task",
    "recovered_failure",
    "history_quote_mixed",
    "keyword_meta_talk",
)
TOPICS = MAIN_TOPICS + CONTROL_TOPICS + CHALLENGE_TOPICS

_FEATURE_KEYS = frozenset(
    {
        "messages_in_window",
        "user_messages",
        "assistant_messages",
        "addressed_to_assistant",
        "direct_question",
        "explicit_help_request",
        "urgent_markers",
        "user_frustration",
        "failure_streak",
        "task_brief_chars",
        "quoted_chars",
        "history_lookup",
        "casual_chat_signals",
        "keyword_hits",
        "context_complete",
    }
)
_KEYWORD_HIT_KEYS = frozenset({"keyword", "context", "directed_at_assistant"})
_CASE_KEYS = frozenset({"schema_version", "case_id", "topic", "note", "features"})


class FeatureError(ValueError):
    """输入特征不合法（结构错误、类型错误或自相矛盾）。"""


@dataclass(frozen=True)
class KeywordHit:
    """一次关键词出现。context 描述它在会话里出现在哪种语境中。"""

    keyword: str
    context: str
    directed_at_assistant: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "keyword": self.keyword,
            "context": self.context,
            "directed_at_assistant": self.directed_at_assistant,
        }


@dataclass(frozen=True)
class ConversationFeatures:
    """一个会话窗口的合成特征快照。所有计数为非负整数，布尔为严格 bool。"""

    messages_in_window: int
    user_messages: int
    assistant_messages: int
    addressed_to_assistant: bool
    direct_question: bool
    explicit_help_request: bool
    urgent_markers: int
    user_frustration: str
    failure_streak: int
    task_brief_chars: int
    quoted_chars: int
    history_lookup: bool
    casual_chat_signals: int
    keyword_hits: tuple[KeywordHit, ...]
    context_complete: bool


@dataclass(frozen=True)
class Case:
    """一条待判定的样本：case_id + topic + 特征。"""

    case_id: str
    topic: str
    features: ConversationFeatures
    note: str = ""


@dataclass(frozen=True)
class Judgement:
    """分类器输出。纯建议：wake_executed 恒为 False，judge 本身不触发任何动作。"""

    case_id: str
    action: str
    reasons: tuple[str, ...]
    rule_trace: tuple[str, ...]
    wake_executed: bool = False
    advisory_only: bool = True

    @property
    def label(self) -> str:
        return ACTION_LABELS[self.action]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": JUDGEMENT_SCHEMA_VERSION,
            "case_id": self.case_id,
            "action": self.action,
            "action_label": self.label,
            "reasons": list(self.reasons),
            "rule_trace": list(self.rule_trace),
            "wake_executed": False,
            "advisory_only": True,
        }


# ---------------------------------------------------------------------------
# 校验辅助
# ---------------------------------------------------------------------------


def _require_bool(value: Any, name: str) -> bool:
    if type(value) is not bool:  # 不接受 0/1，避免布尔与整数混淆
        raise FeatureError(f"{name} 必须是布尔值，实际为 {type(value).__name__}")
    return value


def _require_non_negative_int(value: Any, name: str) -> int:
    if type(value) is not int or value < 0:  # bool 是 int 子类，用 type 严格排除
        raise FeatureError(f"{name} 必须是非负整数，实际为 {value!r}")
    return value


def _require_choice(value: Any, name: str, choices: Iterable[str]) -> str:
    allowed = tuple(choices)
    if not isinstance(value, str) or value not in allowed:
        raise FeatureError(f"{name} 必须是 {allowed} 之一，实际为 {value!r}")
    return value


def parse_keyword_hit(raw: Any, index: int) -> KeywordHit:
    if not isinstance(raw, Mapping):
        raise FeatureError(f"keyword_hits[{index}] 必须是对象")
    keys = set(raw)
    if keys != _KEYWORD_HIT_KEYS:
        missing = sorted(_KEYWORD_HIT_KEYS - keys)
        extra = sorted(keys - _KEYWORD_HIT_KEYS)
        raise FeatureError(f"keyword_hits[{index}] 字段不符：缺少 {missing}，多余 {extra}")
    keyword = raw["keyword"]
    if not isinstance(keyword, str) or not keyword.strip():
        raise FeatureError(f"keyword_hits[{index}].keyword 必须是非空字符串")
    context = _require_choice(raw["context"], f"keyword_hits[{index}].context", KEYWORD_CONTEXTS)
    directed = _require_bool(
        raw["directed_at_assistant"], f"keyword_hits[{index}].directed_at_assistant"
    )
    return KeywordHit(keyword=keyword.strip(), context=context, directed_at_assistant=directed)


def parse_features(raw: Any) -> ConversationFeatures:
    if not isinstance(raw, Mapping):
        raise FeatureError("features 必须是对象")
    keys = set(raw)
    if keys != _FEATURE_KEYS:
        missing = sorted(_FEATURE_KEYS - keys)
        extra = sorted(keys - _FEATURE_KEYS)
        raise FeatureError(f"features 字段不符：缺少 {missing}，多余 {extra}")

    features = ConversationFeatures(
        messages_in_window=_require_non_negative_int(
            raw["messages_in_window"], "messages_in_window"
        ),
        user_messages=_require_non_negative_int(raw["user_messages"], "user_messages"),
        assistant_messages=_require_non_negative_int(
            raw["assistant_messages"], "assistant_messages"
        ),
        addressed_to_assistant=_require_bool(
            raw["addressed_to_assistant"], "addressed_to_assistant"
        ),
        direct_question=_require_bool(raw["direct_question"], "direct_question"),
        explicit_help_request=_require_bool(raw["explicit_help_request"], "explicit_help_request"),
        urgent_markers=_require_non_negative_int(raw["urgent_markers"], "urgent_markers"),
        user_frustration=_require_choice(
            raw["user_frustration"], "user_frustration", FRUSTRATION_LEVELS
        ),
        failure_streak=_require_non_negative_int(raw["failure_streak"], "failure_streak"),
        task_brief_chars=_require_non_negative_int(raw["task_brief_chars"], "task_brief_chars"),
        quoted_chars=_require_non_negative_int(raw["quoted_chars"], "quoted_chars"),
        history_lookup=_require_bool(raw["history_lookup"], "history_lookup"),
        casual_chat_signals=_require_non_negative_int(
            raw["casual_chat_signals"], "casual_chat_signals"
        ),
        context_complete=_require_bool(raw["context_complete"], "context_complete"),
        keyword_hits=(),
    )

    raw_hits = raw["keyword_hits"]
    if not isinstance(raw_hits, list):
        raise FeatureError("keyword_hits 必须是数组")
    hits = tuple(parse_keyword_hit(item, i) for i, item in enumerate(raw_hits))

    # 跨字段一致性：消息计数要能对上。
    if features.user_messages + features.assistant_messages > features.messages_in_window:
        raise FeatureError("user_messages + assistant_messages 不能大于 messages_in_window")
    if features.messages_in_window == 0 and (features.user_messages or features.assistant_messages):
        raise FeatureError("messages_in_window 为 0 时不应有消息计数")
    if features.task_brief_chars > 0 and features.user_messages == 0:
        raise FeatureError("task_brief_chars > 0 需要至少一条用户消息")

    return replace(features, keyword_hits=hits)


def parse_case(raw: Any) -> Case:
    """解析一条样本。拒绝未知顶层字段，避免拼写错误被静默接受。"""
    if not isinstance(raw, Mapping):
        raise FeatureError("样本必须是对象")
    keys = set(raw)
    if not {"schema_version", "case_id", "topic", "features"} <= keys:
        raise FeatureError("样本缺少 schema_version / case_id / topic / features")
    extra = sorted(keys - _CASE_KEYS)
    if extra:
        raise FeatureError(f"样本含未知字段：{extra}")
    version = raw["schema_version"]
    if version != SCHEMA_VERSION:
        raise FeatureError(f"schema_version 必须为 {SCHEMA_VERSION!r}，实际为 {version!r}")
    case_id = raw["case_id"]
    if not isinstance(case_id, str) or not case_id.strip():
        raise FeatureError("case_id 必须是非空字符串")
    topic = _require_choice(raw["topic"], "topic", TOPICS)
    note = raw.get("note", "")
    if not isinstance(note, str):
        raise FeatureError("note 必须是字符串")
    features = parse_features(raw["features"])
    return Case(case_id=case_id.strip(), topic=topic, features=features, note=note)


def parse_dataset(raw: Any) -> list[Case]:
    """解析样本数组（样本集文件就是 JSON 数组）。"""
    if not isinstance(raw, list):
        raise FeatureError("样本集文件必须是 JSON 数组")
    cases = [parse_case(item) for item in raw]
    seen: set[str] = set()
    for case in cases:
        if case.case_id in seen:
            raise FeatureError(f"case_id 重复：{case.case_id}")
        seen.add(case.case_id)
    return cases


# ---------------------------------------------------------------------------
# 特征变换（消融与对照用，均为纯函数）
# ---------------------------------------------------------------------------


def drop_keyword_hits(features: ConversationFeatures) -> ConversationFeatures:
    """消融变体 1：移除全部关键词命中，其它特征原样保留。"""
    return replace(features, keyword_hits=())


def blur_keyword_context(features: ConversationFeatures) -> ConversationFeatures:
    """消融变体 2：保留关键词命中，但抹掉语境与指向标记（语境 unknown、未指向助手）。"""
    blurred = tuple(
        KeywordHit(keyword=hit.keyword, context="unknown", directed_at_assistant=False)
        for hit in features.keyword_hits
    )
    return replace(features, keyword_hits=blurred)


def case_with_features(case: Case, features: ConversationFeatures) -> Case:
    """用新特征替换样本特征，保留 case_id / topic / note。"""
    return replace(case, features=features)
