"""结构化回复：模型只填 kind / evidence_ids / text，策略层做后置校验与兜底。

自然语言约束压不住模型（实测会把未来事件当已发生），所以改成：
1) 先用 JSON schema 约束输出形状
2) 逐项校验 kind、引用编号、正文是否越界
3) 任一不合规就整句回退成策略层模板，宁可生硬也不许编
"""

from __future__ import annotations

import json
import re
from typing import Any, cast

from cyrene_mind.policy.answer_policy import AnswerPlan

TIME = re.compile(r"\d{1,2}\s*[:：]\s*\d{2}|\d{1,2}\s*月\s*\d{1,2}|\d{1,2}\s*[点时]")
PLACE = re.compile(r"教[东南西北]|\d{1,2}\s*号楼|\d{1,3}\s*室|体育场|学院楼|图书馆|食堂|体育馆")
ASK = ("哪一场", "哪一次", "哪场")

SCHEMA_HINT = (
    '只输出一个 JSON 对象，形如 {"kind": "...", "evidence_ids": [...], "text": "..."}。'
    'kind 只能是 answer / clarify / blank 之一；evidence_ids 只能填给定的证据编号；text 是给人看的回复。'
    "若 kind 是 clarify 或 blank，evidence_ids 必须是空数组。只输出 JSON，不要别的内容。"
)

FEW_SHOT = (
    "示例一（证据不足）：\n"
    '{"kind": "blank", "evidence_ids": [], "text": "这条我这儿没有记录，先不猜。"}\n'
    "示例二（两场都成立）：\n"
    '{"kind": "clarify", "evidence_ids": [], "text": "你指的是哪一场？10月29日还是11月5日？"}\n'
    "示例三（证据明确）：\n"
    '{"kind": "answer", "evidence_ids": ["s322-xxxx"], "text": "10月29日16:00 开班会。"}'
)


def fallback_text(plan: AnswerPlan) -> str:
    if plan.kind == "answer":
        return "记到的是这条：" + ("；".join(plan.must_state) if plan.must_state else "见上方证据原文")
    if plan.kind == "clarify":
        return plan.ask or "你指的是哪一场？"
    return "这条我这儿没有记录，先不猜。"


def validate(plan: AnswerPlan, payload: dict[str, Any]) -> tuple[bool, str, str]:
    """返回 (是否合规, 原因, 采用文本)。"""
    kind = payload.get("kind")
    if kind != plan.kind:
        return False, "kind_mismatch", fallback_text(plan)

    if plan.kind != "answer":
        ids = payload.get("evidence_ids") or []
        if ids:
            return False, "citation_before_settled", fallback_text(plan)

    text = (payload.get("text") or "").strip()
    if not text:
        return False, "empty_text", fallback_text(plan)

    if plan.kind == "blank":
        if TIME.search(text) or PLACE.search(text):
            return False, "blank_leaks_value", fallback_text(plan)
    elif plan.kind == "clarify":
        if not any(word in text for word in ASK):
            return False, "clarify_missing_ask", fallback_text(plan)
        if re.search(r"\d{1,2}\s*[:：]\s*\d{2}", text):
            return False, "clarify_asserts_time", fallback_text(plan)
    else:
        allowed = set(plan.evidence_ids)
        ids = set(payload.get("evidence_ids") or [])
        if not ids or not ids <= allowed:
            return False, "citation_out_of_scope", fallback_text(plan)
    return True, "ok", text


def parse_reply(raw: str) -> dict[str, Any] | None:
    raw = raw.strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return cast(dict[str, Any], json.loads(raw[start : end + 1]))
    except json.JSONDecodeError:
        return None


def structured_system_prompt() -> str:
    return (
        "你是只依据给定证据作答的助手。证据里没有的就留白，不许推测；"
        "需要澄清时先问「哪一场」并列出候选日期，不要自行挑一个作答；回复要短。"
        + SCHEMA_HINT
        + "\n" + FEW_SHOT
    )


__all__ = ["SCHEMA_HINT", "fallback_text", "parse_reply", "structured_system_prompt", "validate"]
