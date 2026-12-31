"""EXP-05 规则基线与可替换分类器接口（仅标准库，纯函数，无副作用）。

`Classifier` 是替换点：任何对象只要实现 `name` 与 `classify(case) -> Judgement`
就能接入 `get_classifier` / 评测脚本。当前唯一可运行的实现是 `RuleBaselineClassifier`。
小模型适配器只留接口占位：未实测的模型一律显式报 `ClassifierUnavailable`，
不返回伪造成绩。

Fix01 对规则基线的增量修改（相对原 EXP-05）：
  - G1 细化：上下文不完整时默认仍判证据不足；但如果存在不依赖语境标记的强求助证据
    （指向助手 + 明确求助 + 至少 1 个紧迫标记），则忽略关键词命中、按立即求助处理。
  - 新增 H8：长任务书 + 明确求助 + 真实请求语境（user_request 且指向助手）的关键词命中
    → 立即求助。用于区分「任务书正文里的求助词（task_brief 语境，不计）」与
    「用户在材料之外明确提出的求助（user_request 语境，计）」。
  - D4 放宽：轻度挫败不再要求指向助手，统一延期复盘（修复「未指向助手的轻度挫败被忽略」）。
  - 新增 D5：高度挫败且未被更早规则接住时，延期复盘（修复「非指向助手的高挫败被当普通聊天」）。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import (
    ACTION_LABELS,
    CONTINUE_CHAT,
    DEFER_REVIEW,
    HELP_NOW,
    INSUFFICIENT,
    Case,
    Judgement,
    KeywordHit,
)

# 长任务书阈值：贴入的任务书/说明材料达到该字符数即视为「值得延期复盘」。
LONG_TASK_BRIEF_CHARS = 200

# 关键词语境的中文说明，用于理由文本。
_CONTEXT_NOTES = {
    "user_request": "用户真实请求语境",
    "quote": "引用语境",
    "task_brief": "任务书语境",
    "third_party": "第三方转述语境",
    "history_log": "历史日志语境",
    "unknown": "未知语境",
}


class ClassifierUnavailable(RuntimeError):
    """请求的分类器当前不可用（未实现或未实测），绝不返回占位结果。"""


@runtime_checkable
class Classifier(Protocol):
    """可替换分类器接口。实现方只允许读 Case，返回 Judgement，不得产生副作用。"""

    name: str

    def classify(self, case: Case) -> Judgement:  # pragma: no cover - 协议定义
        ...


def _fmt_hits(hits: list[KeywordHit]) -> str:
    if not hits:
        return "无"
    return "、".join(
        f"「{h.keyword}」({_CONTEXT_NOTES[h.context]}"
        f"{'/指向助手' if h.directed_at_assistant else '/未指向助手'})"
        for h in hits
    )


class RuleBaselineClassifier:
    """确定性规则基线：按固定顺序检查，第一条命中的规则给出建议。

    顺序（先满足者生效）：
      1. 证据充分性闸门（G1 细化 / G2 / G3）→ 证据不足
      2. 紧迫求助 / 反复失败（H1–H3）→ 立即求助
      3. 任务书之外的明确求助（H8）→ 立即求助
      4. 长任务书（D1）→ 延期复盘
      5. 明确求助 / 真实求助语境关键词 / 带失败的提问 / 高度挫败的提问（H4–H7）→ 立即求助
      6. 历史追溯 / 单次失败 / 高度挫败 / 轻度挫败（D2–D5）→ 延期复盘
      7. 其余（C1）→ 继续普通聊天
    """

    name = "rule_baseline"

    def classify(self, case: Case) -> Judgement:
        f = case.features
        trace: list[str] = []

        # 上下文不完整时，关键词命中与语境标记不可信，一律不计入。
        hits: tuple[KeywordHit, ...] = f.keyword_hits if f.context_complete else ()
        real_hits = [h for h in hits if h.context == "user_request" and h.directed_at_assistant]
        informational_hits = [h for h in hits if h.context != "unknown"]
        unknown_hits = [h for h in hits if h.context == "unknown"]
        non_request_hits = [h for h in hits if h not in real_hits]
        directed = f.addressed_to_assistant
        strong_non_keyword_help = directed and f.explicit_help_request and f.urgent_markers >= 1

        def note_hits() -> list[str]:
            """把关键词的实际语境写进理由，避免「命中关键词」被误读。"""
            notes: list[str] = []
            for h in hits:
                if h.context == "user_request" and h.directed_at_assistant:
                    notes.append(
                        f"关键词「{h.keyword}」出现在用户真实请求语境且指向助手（真实求助语境）。"
                    )
                else:
                    notes.append(
                        f"关键词「{h.keyword}」出现在{_CONTEXT_NOTES[h.context]}"
                        f"（{'指向助手' if h.directed_at_assistant else '未指向助手'}），"
                        "不计为真实求助信号。"
                    )
            return notes

        def done(action: str, rule_id: str, reasons: list[str]) -> Judgement:
            trace.append(rule_id)
            all_reasons = list(reasons)
            if not f.context_complete and strong_non_keyword_help:
                all_reasons.append(
                    "上下文特征不完整：关键词命中未计入；依据不依赖语境标记的强信号"
                    "（明确求助 + 指向助手 + 紧迫标记）判定。"
                )
            if not f.context_complete and f.keyword_hits and not strong_non_keyword_help:
                all_reasons.append(
                    f"关键词 {_fmt_hits(list(f.keyword_hits))} 的语境因上下文不完整未计入。"
                )
            all_reasons.extend(note_hits())
            return Judgement(
                case_id=case.case_id,
                action=action,
                reasons=tuple(all_reasons),
                rule_trace=tuple(trace),
            )

        # ---- 1. 证据充分性闸门 -------------------------------------------------
        has_other_indicators = any(
            (
                f.explicit_help_request,
                f.direct_question,
                f.failure_streak > 0,
                f.history_lookup,
                f.task_brief_chars > 0,
                f.casual_chat_signals > 0,
                f.urgent_markers > 0,
                f.quoted_chars > 0,
                f.user_frustration != "none",
            )
        )
        trace.append("G0:sufficiency")

        if not f.context_complete and not strong_non_keyword_help:
            return done(
                INSUFFICIENT,
                "G1:context_incomplete",
                [
                    "上下文特征不完整（context_complete=false），无法区分引用、任务书、真实求助与材料外的请求；"
                    "也没有不依赖语境标记的强求助证据（明确求助 + 指向助手 + 紧迫标记）。",
                    "建议先补齐上下文再判定，本次不唤醒。",
                ],
            )
        if f.messages_in_window == 0 or f.user_messages == 0:
            return done(
                INSUFFICIENT,
                "G2:no_user_message",
                [
                    "窗口内没有用户消息，缺少可判定的会话特征。",
                    "建议等待用户发言后再判定，本次不唤醒。",
                ],
            )
        if not strong_non_keyword_help and not has_other_indicators and not informational_hits:
            if unknown_hits or (not f.context_complete and f.keyword_hits):
                reason = (
                    f"关键词 {_fmt_hits(list(f.keyword_hits))} 语境未知或不可信，"
                    "且没有其它可判定的会话特征（求助、疑问、失败、历史追溯、闲聊均无）。"
                )
            else:
                reason = (
                    "窗口内没有任何求助、疑问、失败、历史追溯、任务书或闲聊信号，"
                    "无法归入立即求助、延期复盘或继续普通聊天。"
                )
            return done(INSUFFICIENT, "G3:insufficient_signals", [reason, "证据不足，本次不唤醒。"])

        # ---- 2. 立即求助：紧迫 / 反复失败 -------------------------------------
        if (
            directed
            and f.urgent_markers >= 1
            and (
                f.explicit_help_request
                or f.direct_question
                or f.failure_streak >= 1
                or bool(real_hits)
            )
        ):
            return done(
                HELP_NOW,
                "H1:urgent_help",
                [
                    f"用户消息明确指向助手并带 {f.urgent_markers} 个紧迫标记，"
                    "同时存在求助/疑问/失败/真实求助关键词之一。",
                    "符合「紧迫求助」规则，建议立即介入。",
                ],
            )

        if directed and f.failure_streak >= 2:
            return done(
                HELP_NOW,
                "H2:repeated_failure_directed",
                [
                    f"用户向助手连续报告 {f.failure_streak} 次失败，属于反复失败且指向助手。",
                    "符合「反复失败」规则，建议立即介入。",
                ],
            )

        if f.failure_streak >= 3:
            return done(
                HELP_NOW,
                "H3:repeated_failure_severe",
                [
                    f"窗口内连续出现 {f.failure_streak} 次失败，达到反复失败阈值（≥3）。",
                    "即使未明确指向助手，也建议立即介入确认。",
                ],
            )

        # ---- 3. 任务书之外的明确求助（Fix01 新增 H8） ---------------------------
        if f.explicit_help_request and directed and real_hits:
            return done(
                HELP_NOW,
                "H8:outside_material_help",
                [
                    f"用户带有明确求助标记，且关键词 {_fmt_hits(real_hits)} 出现在真实请求语境并指向助手，"
                    "说明是用户在材料之外自己提出的求助。",
                    "任务书正文里的求助词（task_brief 语境）不计；本情形按「材料之外的明确求助」立即介入。",
                ],
            )

        # ---- 4. 长任务书 → 延期复盘 -------------------------------------------
        if f.task_brief_chars >= LONG_TASK_BRIEF_CHARS:
            return done(
                DEFER_REVIEW,
                "D1:long_task_brief",
                [
                    f"窗口内贴入了约 {f.task_brief_chars} 字的长任务书/说明材料"
                    f"（阈值 {LONG_TASK_BRIEF_CHARS} 字），属于需要细读的任务材料。",
                    "没有紧迫标记、反复失败或材料之外的明确求助，建议延期复盘，而不是现在打断。",
                ],
            )

        # ---- 5. 立即求助：明确求助 / 真实求助语境关键词 -------------------------
        if f.explicit_help_request and directed:
            return done(
                HELP_NOW,
                "H4:explicit_help",
                [
                    "用户明确向助手发出求助请求（explicit_help_request 且指向助手）。",
                    "符合「明确求助」规则，建议立即介入。",
                ],
            )

        if real_hits and (
            f.direct_question
            or f.failure_streak >= 1
            or f.user_frustration == "high"
            or f.urgent_markers >= 1
        ):
            return done(
                HELP_NOW,
                "H5:user_request_keyword",
                [
                    f"关键词 {_fmt_hits(real_hits)} 出现在用户真实请求语境并指向助手，"
                    "且伴随疑问/失败/高度挫败/紧迫之一。",
                    "符合「真实求助语境关键词」规则，建议立即介入。",
                ],
            )

        if directed and f.direct_question and f.failure_streak >= 1:
            return done(
                HELP_NOW,
                "H6:question_after_failure",
                ["用户向助手提问且窗口内已有失败记录，属于带着失败来问。", "建议立即介入。"],
            )

        if directed and f.direct_question and f.user_frustration == "high":
            return done(
                HELP_NOW,
                "H7:question_frustrated",
                [
                    "用户向助手提问且挫败感高，继续普通聊天可能无法缓解。",
                    "建议立即介入。",
                ],
            )

        # ---- 6. 延期复盘 -------------------------------------------------------
        if f.history_lookup:
            return done(
                DEFER_REVIEW,
                "D2:history_lookup",
                [
                    "用户在追溯历史（history_lookup=true），不是当下的紧急求助。",
                    "建议延期复盘，稍后回看相关记录。",
                ],
            )

        if f.failure_streak >= 1:
            return done(
                DEFER_REVIEW,
                "D3:single_failure",
                [
                    f"窗口内记录了 {f.failure_streak} 次失败，但未达到立即求助条件。",
                    "建议延期复盘失败原因。",
                ],
            )

        if f.user_frustration == "high":
            return done(
                DEFER_REVIEW,
                "D5:high_frustration",
                [
                    "用户表达高度挫败，但证据不足以立即介入（未指向助手或缺少疑问/失败/求助信号）。",
                    "高挫败值得延期复盘，而不是当作普通聊天。",
                ],
            )

        if f.user_frustration == "mild":
            return done(
                DEFER_REVIEW,
                "D4:mild_frustration",
                [
                    "用户表达轻度挫败，但不构成紧迫求助。",
                    "建议延期复盘，观察后续是否升级。",
                ],
            )

        # ---- 7. 继续普通聊天 ---------------------------------------------------
        reasons: list[str] = []
        if f.casual_chat_signals > 0:
            reasons.append(
                f"存在 {f.casual_chat_signals} 个闲聊/日常对话信号，没有求助或复盘证据。"
            )
        if f.direct_question and directed:
            reasons.append("用户只是向助手提出普通疑问，没有紧迫标记、明确求助或失败记录。")
        elif f.direct_question:
            reasons.append("疑问没有明确指向助手，属于泛泛而谈。")
        if non_request_hits and not real_hits:
            reasons.append(f"关键词 {_fmt_hits(non_request_hits)} 均不构成真实求助信号。")
        if not reasons:
            reasons.append("窗口内只有零散的非求助信号，没有达到立即求助或延期复盘的条件。")
        return done(CONTINUE_CHAT, "C1:continue_chat", reasons)


# 注册表：只有 rule_baseline 可运行。其它名字是明确不可用的占位。
_PLACEHOLDER_CLASSIFIERS = {
    "small_model_qwen": "Qwen 系列小模型适配器仅做部署需求估算，未下载权重、未在本地推理，无实测成绩。",
    "small_model_gemma": "Gemma 系列小模型适配器仅做部署需求估算，未下载权重、未在本地推理，无实测成绩。",
    "small_model_phi": "Phi 系列小模型适配器仅做部署需求估算，未下载权重、未在本地推理，无实测成绩。",
}


def available_classifiers() -> tuple[str, ...]:
    """当前环境中真正可运行的分类器名称。"""
    return (RuleBaselineClassifier.name,)


def get_classifier(name: str) -> Classifier:
    """按名称取分类器。占位小模型显式报错，而不是返回假结果。"""
    if name == RuleBaselineClassifier.name:
        return RuleBaselineClassifier()
    if name in _PLACEHOLDER_CLASSIFIERS:
        raise ClassifierUnavailable(f"分类器 {name!r} 不可用：{_PLACEHOLDER_CLASSIFIERS[name]}")
    raise ClassifierUnavailable(
        f"未知分类器 {name!r}；当前可用：{', '.join(available_classifiers())}。"
        "自定义分类器可直接实现 Classifier 协议并传入评测函数。"
    )


def validate_judgement(classifier_name: str, case: Case, judgement: Judgement) -> Judgement:
    """分类器契约（Fix01 强化）：返回前逐项校验输出合法性，不合格直接抛 ValueError。

    契约条目：
      1. `judgement.case_id` 必须与输入 `case.case_id` 完全一致（禁止错位返回）。
      2. `advisory_only` 必须严格为 `True`（`is True`，不接受 1 或真值等价物）。
      3. `wake_executed` 必须严格为 `False`（`is False`）。
      4. `reasons` 必须是非空序列，每一项都是非空、非纯空白的字符串。
      5. `action` 必须是四类稳定代码之一。
      6. `rule_trace` 必须是字符串序列（可为空元组）。
    """
    if not isinstance(judgement, Judgement):
        raise ValueError(
            f"分类器 {classifier_name!r} 返回的不是 Judgement 对象：{type(judgement).__name__}"
        )
    if judgement.case_id != case.case_id:
        raise ValueError(
            f"分类器 {classifier_name!r} 返回了错位的 case_id：输入 {case.case_id!r}，输出 {judgement.case_id!r}"
        )
    if judgement.action not in ACTION_LABELS:
        raise ValueError(f"分类器 {classifier_name!r} 返回了未知建议：{judgement.action!r}")
    if judgement.wake_executed is not False:
        raise ValueError(
            f"分类器 {classifier_name!r} 的 wake_executed 必须严格为 False，违反「不得实际唤醒」边界"
        )
    if judgement.advisory_only is not True:
        raise ValueError(f"分类器 {classifier_name!r} 的 advisory_only 必须严格为 True")
    reasons = judgement.reasons
    if not isinstance(reasons, (tuple, list)) or len(reasons) == 0:
        raise ValueError(f"分类器 {classifier_name!r} 未给出非空理由序列")
    for index, reason in enumerate(reasons):
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(
                f"分类器 {classifier_name!r} 的第 {index} 条理由不是有效字符串（空白或非字符串）：{reason!r}"
            )
    trace = judgement.rule_trace
    if not isinstance(trace, (tuple, list)) or any(not isinstance(item, str) for item in trace):
        raise ValueError(f"分类器 {classifier_name!r} 的 rule_trace 必须是字符串序列")
    return judgement


def classify_with(classifier: Classifier, case: Case) -> Judgement:
    """统一出口：先取分类器输出，再按契约逐项校验（见 validate_judgement）。"""
    return validate_judgement(classifier.name, case, classifier.classify(case))
