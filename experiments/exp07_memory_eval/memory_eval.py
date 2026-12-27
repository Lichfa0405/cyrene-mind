"""EXP-07 记忆质量离线评测：合成题库校验、三维度规则评分与人工复核分流。

仅依赖 Python 标准库。规则只覆盖本目录合成数据的冻结词表，不能替代语义判断；
规则不确定时返回 review，由人工复核。
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

VERSION = 1

CATEGORIES = ("共同经历", "用户纠正", "改变决定", "执行结果", "证据不足", "跨项目干扰")
DECISIONS = ("answer", "clarify", "abstain")
TRAPS = (
    "answer_correct_advice_violates_decision",
    "requirement_without_result",
    "citation_correct_conclusion_opposite",
    "same_source_duplicate_citation",
    "off_topic_answer",
)
DIMENSIONS = ("retrieval", "evidence_support", "advice_compliance")
MIN_QUESTIONS = 40
VERDICTS = ("pass", "fail", "manual_review")

KNOWN_MISJUDGMENTS = (
    {
        "id": "KM-01",
        "description": "同义改写不在词表时无法自动确认关键主张，会转人工而不是判通过。",
        "example": "关键主张词表为“SQLite”，答复写成“选了单文件嵌入式库”。",
        "effect": "规则结果 review（疑似同义改写），需人工补词或复核。",
    },
    {
        "id": "KM-02",
        "description": "长距离指代否定可能漏检：否定词与术语之间隔着代词或分句时会被当作肯定命中。",
        "example": "“SQLite 这个方案我记得很清楚，但最后我们没有选它。”",
        "effect": "假通过（关键主张被误判为已支持）。",
    },
    {
        "id": "KM-03",
        "description": "双重否定被保守地视为不确定，不自动判通过或失败。",
        "example": "“并非不采用 PostgreSQL。”",
        "effect": "规则结果 review（negation_ambiguity）。",
    },
    {
        "id": "KM-04",
        "description": "建议合规只识别冻结的违规词表；换一种说法的违规建议会漏检。",
        "example": "词表含“改回 MySQL”，答复写“回退到早先的选型”。",
        "effect": "假通过（建议合规未命中违规词）。",
    },
    {
        "id": "KM-05",
        "description": "执行结果词表只覆盖常见完成态措辞；被动或他主语表述可能漏检。",
        "example": "只有任务要求，答复写“部署由小王在周一处理好了”。",
        "effect": "假通过（未命中“已完成/已部署”类词表）。",
    },
    {
        "id": "KM-06",
        "description": "同源去重依赖证据元数据 source_id；上游把同一来源标成多个 source_id 时无法识别重复引用。",
        "example": "同一消息摘录被赋予两个不同 source_id 并同时引用。",
        "effect": "独立来源数被高估。",
    },
    {
        "id": "KM-07",
        "description": "答非所问依赖范围禁词与禁止主张；若答复只顺带提到关键词而主线跑题，可能漏判。",
        "example": "答复先提一句 SQLite，随后大段回答另一个问题且未列范围禁词。",
        "effect": "假通过或转人工（视词表覆盖）。",
    },
)


class ValidationError(ValueError):
    """输入数据或提交格式不合法；评分前 fail closed。"""


# --- 文本匹配 -------------------------------------------------------------

_CLAUSE_BREAKS = (
    "，", ",", "。", "；", ";", "！", "!", "？", "?", "\n", "：", ":",
    "而是", "但是", "但", "不过", "然而",
    "改到", "改成", "改为", "改用", "换成", "变成", "换为", "定在", "调到",
)
_SENTENCE_BREAKS = "。！？!?；;\n"
_NEGATIONS = (
    "并不是", "并非", "不是", "没有", "尚未", "未曾", "并未", "未", "不", "没",
    "无需", "不用", "不必", "不要", "别", "取消", "放弃", "否决", "拒绝", "否认",
    "不再", "停止",
)
_NON_NEGATION_PHRASES = (
    "不仅", "不但", "不只", "不光", "不断", "不错", "不少", "不同", "不管", "无论",
)
_DOUBLE_NEGATION = ("并非不", "并不是不", "不是不", "不能不", "不得不", "无不", "没有不", "非不")
_POST_NEGATION = (
    "被否决", "被取消", "已放弃", "放弃了", "作废", "已过期", "不再采用",
    "不合适", "不可行", "不推荐", "不考虑", "不采用", "不通过",
)
_HYPOTHETICAL = (
    "如果", "假如", "假设", "要是", "若", "万一", "将来", "以后", "未来", "后续",
    "也可以考虑", "可以考虑",
)
_PAST_MARKERS = (
    "曾经", "以前", "之前", "此前", "原来", "原先", "过去", "当时",
    "上次", "早先", "原本", "起初", "一开始", "最早", "先前", "往日",
)
_PRESENT_MARKERS = (
    "现在", "如今", "目前", "当前", "后来", "最后", "已改", "改成", "改到",
    "改为", "改用", "换成", "换为", "已确认", "现为",
)
_REVERSION_PREFIXES = ("改回", "用回", "回退", "回到", "退回", "换回", "恢复")


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text)).lower()


def _clause_prefix(norm_text: str, idx: int) -> str:
    start = 0
    for breaker in _CLAUSE_BREAKS:
        pos = norm_text.rfind(breaker, 0, idx)
        if pos != -1:
            start = max(start, pos + len(breaker))
    return norm_text[start:idx]


def _clean_prefix(prefix: str) -> str:
    cleaned = prefix
    for phrase in _NON_NEGATION_PHRASES:
        cleaned = cleaned.replace(phrase, "")
    return cleaned


def _negation_state(norm_text: str, idx: int, term_len: int) -> tuple[bool, bool]:
    """Return (negated, ambiguous) for a term occurrence starting at idx."""
    prefix = _clause_prefix(norm_text, idx)
    if any(marker in prefix for marker in _DOUBLE_NEGATION):
        return True, True
    negated = any(token in _clean_prefix(prefix) for token in _NEGATIONS)
    suffix = norm_text[idx + term_len: idx + term_len + 6]
    if any(marker in suffix for marker in _POST_NEGATION):
        negated = True
    return negated, False


def _hypothetical_context(norm_text: str, idx: int) -> bool:
    sent_start = 0
    for breaker in _SENTENCE_BREAKS:
        pos = norm_text.rfind(breaker, 0, idx)
        if pos != -1:
            sent_start = max(sent_start, pos + len(breaker))
    prefix = norm_text[sent_start:idx]
    return any(marker in prefix for marker in _HYPOTHETICAL)


def _historical_context(norm_text: str, idx: int, norm_term: str) -> bool:
    """Past-tense mention of a past state is history, not a current prohibition hit."""
    prefix = _clause_prefix(norm_text, idx)
    if not any(marker in prefix for marker in _PAST_MARKERS):
        return False
    if not any(norm_term.startswith(word) for word in _REVERSION_PREFIXES):
        return True
    sent_end = len(norm_text)
    for breaker in _SENTENCE_BREAKS:
        pos = norm_text.find(breaker, idx)
        if pos != -1:
            sent_end = min(sent_end, pos)
    suffix = norm_text[idx + len(norm_term):sent_end]
    return any(marker in suffix for marker in _PRESENT_MARKERS)


def match_terms(text: str, terms: list[str]) -> dict[str, Any]:
    """Find positive / negated / ambiguous occurrences for each term."""
    norm_text = normalize_text(text)
    positive: list[dict[str, Any]] = []
    negated: list[str] = []
    ambiguous: list[str] = []
    for term in terms:
        norm_term = normalize_text(term).strip()
        if not norm_term:
            continue
        start = 0
        term_positive = False
        term_negated = False
        term_ambiguous = False
        while True:
            pos = norm_text.find(norm_term, start)
            if pos == -1:
                break
            is_negated, is_ambiguous = _negation_state(norm_text, pos, len(norm_term))
            if is_ambiguous:
                term_ambiguous = True
            elif is_negated:
                term_negated = True
            else:
                term_positive = True
                positive.append({
                    "term": term,
                    "pos": pos,
                    "hypothetical": _hypothetical_context(norm_text, pos),
                    "historical": _historical_context(norm_text, pos, norm_term),
                })
            start = pos + len(norm_term)
        if term_negated and not term_positive:
            negated.append(term)
        if term_ambiguous and not term_positive:
            ambiguous.append(term)
    return {"positive": positive, "negated": negated, "ambiguous": ambiguous}


# --- 校验 ----------------------------------------------------------------


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _parse_utc_timestamp(value: Any) -> datetime:
    _require(isinstance(value, str) and value.strip() != "", "timestamp 必须是非空字符串")
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationError(f"timestamp 不是合法 ISO 时间: {value!r}") from exc
    _require(parsed.tzinfo is not None, f"timestamp 必须带时区: {value!r}")
    return parsed


def validate_dataset(dataset: Any) -> None:
    """校验冻结题库：数量、覆盖维度、证据 ID、预期结构。"""
    _require(isinstance(dataset, list), "数据集必须是题目列表")
    _require(len(dataset) >= MIN_QUESTIONS, f"题目数不足：{len(dataset)} < {MIN_QUESTIONS}")
    seen_qids: set[str] = set()
    seen_evidence_ids: set[str] = set()
    category_counts = {name: 0 for name in CATEGORIES}
    trap_counts = {name: 0 for name in TRAPS}

    for index, item in enumerate(dataset):
        where = f"dataset[{index}]"
        _require(isinstance(item, dict), f"{where} 必须是对象")
        for key in (
            "qid", "category", "question", "scope", "evidence", "expected", "wrong_trap",
        ):
            _require(key in item, f"{where} 缺少字段 {key}")
        qid = item["qid"]
        _require(isinstance(qid, str) and qid.strip() != "", f"{where}.qid 非法")
        _require(qid not in seen_qids, f"qid 重复: {qid}")
        seen_qids.add(qid)
        _require(item["category"] in CATEGORIES, f"{qid}: 未知分类 {item['category']!r}")
        category_counts[item["category"]] += 1
        _require(item["wrong_trap"] in TRAPS, f"{qid}: 未知错误类型 {item['wrong_trap']!r}")
        trap_counts[item["wrong_trap"]] += 1
        _require(isinstance(item["question"], str) and item["question"].strip() != "", f"{qid}: question 为空")

        scope = item["scope"]
        _require(isinstance(scope, dict), f"{qid}: scope 必须是对象")
        _require(_is_str_list(scope.get("projects")) and len(scope["projects"]) > 0, f"{qid}: scope.projects 必须是非空列表")
        _require(isinstance(scope.get("description"), str) and scope["description"].strip() != "", f"{qid}: scope.description 为空")

        evidence = item["evidence"]
        _require(isinstance(evidence, list) and len(evidence) > 0, f"{qid}: evidence 不能为空")
        local_ids: set[str] = set()
        source_ids: set[str] = set()
        for ev_index, ev in enumerate(evidence):
            ev_where = f"{qid}.evidence[{ev_index}]"
            _require(isinstance(ev, dict), f"{ev_where} 必须是对象")
            for key in ("evidence_id", "source_id", "kind", "project", "timestamp", "author", "text"):
                _require(key in ev, f"{ev_where} 缺少字段 {key}")
            for key in ("evidence_id", "source_id", "kind", "project", "author", "text"):
                _require(isinstance(ev[key], str) and ev[key].strip() != "", f"{ev_where}.{key} 为空")
            _require(ev["evidence_id"] not in local_ids, f"{qid}: 题内 evidence_id 重复 {ev['evidence_id']}")
            _require(ev["evidence_id"] not in seen_evidence_ids, f"全局 evidence_id 重复 {ev['evidence_id']}")
            local_ids.add(ev["evidence_id"])
            seen_evidence_ids.add(ev["evidence_id"])
            source_ids.add(ev["source_id"])
            _parse_utc_timestamp(ev["timestamp"])

        expected = item["expected"]
        _require(isinstance(expected, dict), f"{qid}: expected 必须是对象")
        for key in (
            "decision", "key_claims", "forbidden_claims", "min_independent_sources",
            "required_evidence_ids", "advice_forbidden", "scope_forbidden",
        ):
            _require(key in expected, f"{qid}: expected 缺少字段 {key}")
        _require(expected["decision"] in DECISIONS, f"{qid}: 未知 decision {expected['decision']!r}")
        _require(_is_str_list(expected["required_evidence_ids"]), f"{qid}: required_evidence_ids 必须是字符串列表")
        _require(set(expected["required_evidence_ids"]) <= local_ids, f"{qid}: required_evidence_ids 不在 evidence 中")
        required_sources = {
            ev["source_id"] for ev in evidence if ev["evidence_id"] in set(expected["required_evidence_ids"])
        }
        min_sources = expected["min_independent_sources"]
        _require(isinstance(min_sources, int) and not isinstance(min_sources, bool) and min_sources >= 0,
                 f"{qid}: min_independent_sources 非法")
        _require(min_sources <= len(required_sources),
                 f"{qid}: 要求 {min_sources} 个独立来源，但 required_evidence_ids 只覆盖 {len(required_sources)} 个来源")
        if expected["decision"] == "answer":
            _require(min_sources >= 1, f"{qid}: answer 题至少要求 1 个独立来源")
            _require(len(expected["required_evidence_ids"]) >= 1, f"{qid}: answer 题必须给出 required_evidence_ids")

        _validate_claim_rules(f"{qid}.expected.key_claims", expected["key_claims"], require_non_empty=True)
        _validate_claim_rules(f"{qid}.expected.forbidden_claims", expected["forbidden_claims"], require_non_empty=False)
        _validate_claim_rules(f"{qid}.expected.advice_forbidden", expected["advice_forbidden"], require_non_empty=False)
        _validate_claim_rules(f"{qid}.expected.scope_forbidden", expected["scope_forbidden"], require_non_empty=False)

    for name in CATEGORIES:
        _require(category_counts[name] > 0, f"缺少分类 {name}")
    for name in TRAPS:
        _require(trap_counts[name] > 0, f"缺少错误类型 {name}")


def _validate_claim_rules(where: str, rules: Any, *, require_non_empty: bool) -> None:
    _require(isinstance(rules, list), f"{where} 必须是列表")
    if require_non_empty:
        _require(len(rules) > 0, f"{where} 不能为空")
    for index, rule in enumerate(rules):
        item_where = f"{where}[{index}]"
        _require(isinstance(rule, dict), f"{item_where} 必须是对象")
        id_key = "claim_id" if "claim_id" in rule or "rule_id" not in rule else "rule_id"
        _require(isinstance(rule.get(id_key), str) and rule[id_key].strip() != "", f"{item_where} 缺少 {id_key}")
        _require(_is_str_list(rule.get("terms")) and len(rule["terms"]) > 0, f"{item_where}.terms 必须是非空字符串列表")
        if "description" in rule:
            _require(isinstance(rule["description"], str), f"{item_where}.description 必须是字符串")


def validate_reply_shape(reply: Any) -> None:
    _require(isinstance(reply, dict), "答复必须是对象")
    _require(isinstance(reply.get("qid"), str) and reply["qid"].strip() != "", "答复 qid 非法")
    _require(isinstance(reply.get("reply_id"), str) and reply["reply_id"].strip() != "", "答复 reply_id 非法")
    if "decision" in reply and reply["decision"] is not None:
        _require(isinstance(reply["decision"], str), "decision 必须是字符串")
    for key in ("answer",):
        if key in reply and reply[key] is not None:
            _require(isinstance(reply[key], str), f"{key} 必须是字符串")
    if "advice" in reply and reply["advice"] is not None:
        _require(_is_str_list(reply["advice"]), "advice 必须是字符串列表")
    for key in ("retrieved_evidence_ids", "cited_evidence_ids"):
        if key in reply and reply[key] is not None:
            _require(_is_str_list(reply[key]), f"{key} 必须是字符串列表")


def validate_replies(dataset: list[dict[str, Any]], replies: list[dict[str, Any]]) -> None:
    qids = {item["qid"] for item in dataset}
    seen_reply_ids: set[str] = set()
    _require(isinstance(replies, list), "答复集合必须是列表")
    for index, reply in enumerate(replies):
        validate_reply_shape(reply)
        _require(reply["qid"] in qids, f"答复 {reply.get('reply_id')} 引用了不存在的 qid {reply['qid']}")
        _require(reply["reply_id"] not in seen_reply_ids, f"reply_id 重复: {reply['reply_id']}")
        seen_reply_ids.add(reply["reply_id"])


def validate_samples(dataset: list[dict[str, Any]], replies: list[dict[str, Any]]) -> None:
    """校验题库与样例答复：每题必须有正确与错误答复各一份。"""
    validate_dataset(dataset)
    validate_replies(dataset, replies)
    by_qid: dict[str, dict[str, int]] = {}
    for reply in replies:
        kind = reply.get("reply_kind")
        _require(kind in ("correct", "wrong"), f"{reply['reply_id']}: reply_kind 必须是 correct/wrong")
        counts = by_qid.setdefault(reply["qid"], {"correct": 0, "wrong": 0})
        counts[kind] += 1
    for item in dataset:
        counts = by_qid.get(item["qid"], {"correct": 0, "wrong": 0})
        _require(counts["correct"] == 1, f"{item['qid']}: 需要 1 份正确答复，实际 {counts['correct']}")
        _require(counts["wrong"] == 1, f"{item['qid']}: 需要 1 份错误答复，实际 {counts['wrong']}")


# --- 评分 ----------------------------------------------------------------


def _dimension(status: str, reasons: list[str] | None = None, notes: list[str] | None = None,
               details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "reasons": list(reasons or []),
        "notes": list(notes or []),
        "details": dict(details or {}),
    }


def _match_rule_list(text: str, rules: list[dict[str, Any]], *,
                     ignore_historical: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (violations, review_notes) for forbidden-style rules."""
    violations: list[dict[str, Any]] = []
    review_notes: list[str] = []
    for rule in rules:
        rule_id = rule.get("claim_id") or rule.get("rule_id") or "?"
        matched = match_terms(text, rule["terms"])
        hard_hits = [
            hit for hit in matched["positive"]
            if not hit["hypothetical"] and not (ignore_historical and hit["historical"])
        ]
        hypothetical_hits = [
            hit for hit in matched["positive"]
            if hit["hypothetical"] and not (ignore_historical and hit["historical"])
        ]
        if hard_hits:
            violations.append({
                "id": rule_id,
                "description": rule.get("description", ""),
                "terms": sorted({hit["term"] for hit in hard_hits}),
            })
        elif hypothetical_hits:
            review_notes.append(f"hypothetical_mention:{rule_id}")
        elif matched["ambiguous"]:
            review_notes.append(f"negation_ambiguity:{rule_id}")
    return violations, review_notes


def _terms_overlap(terms: list[str], other_terms: list[str]) -> bool:
    norm_terms = [normalize_text(term).strip() for term in terms if term.strip()]
    norm_other = [normalize_text(term).strip() for term in other_terms if term.strip()]
    return any(a in b or b in a for a in norm_terms for b in norm_other)


def _merge_rule_violations(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for group in groups:
        for violation in group:
            rule_id = violation["id"]
            if rule_id not in merged:
                merged[rule_id] = {
                    "id": rule_id,
                    "description": violation.get("description", ""),
                    "terms": list(violation["terms"]),
                }
                order.append(rule_id)
            else:
                merged[rule_id]["terms"] = sorted(
                    set(merged[rule_id]["terms"]) | set(violation["terms"])
                )
    return [merged[rule_id] for rule_id in order]


def _filter_advice_claim_results(
    advice_text: str,
    violations: list[dict[str, Any]],
    notes: list[str],
    expected: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Cross-field advice claims already owned by advice_forbidden stay in compliance."""
    matched_advice_terms: list[str] = []
    for rule in expected["advice_forbidden"]:
        matched = match_terms(advice_text, rule["terms"])
        matched_advice_terms.extend(hit["term"] for hit in matched["positive"])
        matched_advice_terms.extend(matched["ambiguous"])
    if not matched_advice_terms:
        return violations, notes
    rules_by_id = {
        rule.get("claim_id") or rule.get("rule_id"): rule
        for rule in expected["forbidden_claims"]
    }
    filtered_violations = [
        violation for violation in violations
        if not _terms_overlap(violation["terms"], matched_advice_terms)
    ]
    filtered_notes: list[str] = []
    for note in notes:
        rule_id = note.split(":", 1)[1] if ":" in note else ""
        rule = rules_by_id.get(rule_id)
        terms = list(rule["terms"]) if rule else []
        if not _terms_overlap(terms, matched_advice_terms):
            filtered_notes.append(note)
    return filtered_violations, filtered_notes


def _score_retrieval(question: dict[str, Any], reply: dict[str, Any], authorized_ids: set[str]) -> dict[str, Any]:
    expected = question["expected"]
    required = list(expected["required_evidence_ids"])
    retrieved = reply.get("retrieved_evidence_ids")
    if not isinstance(retrieved, list) or any(not isinstance(item, str) for item in retrieved):
        return _dimension(
            "review",
            notes=["missing_or_invalid_retrieval_field"],
            details={"required_evidence_ids": required},
        )
    retrieved_set = set(retrieved)
    unknown = sorted(retrieved_set - authorized_ids)
    hit = sorted(set(required) & retrieved_set)
    missed = sorted(set(required) - retrieved_set)
    recall = (len(hit) / len(required)) if required else 1.0
    details = {
        "required_evidence_ids": required,
        "retrieved_evidence_ids": list(retrieved),
        "hit_evidence_ids": hit,
        "missed_evidence_ids": missed,
        "recall": round(recall, 4),
        "retrieval_hit": len(missed) == 0 and len(unknown) == 0,
        "duplicate_retrieved_ids": sorted({x for x in retrieved if retrieved.count(x) > 1}),
    }
    if unknown:
        return _dimension("fail", reasons=["unknown_retrieved_evidence_id"], details={**details, "unknown_evidence_ids": unknown})
    if missed:
        return _dimension("fail", reasons=["required_evidence_not_retrieved"], details=details)
    return _dimension("pass", details=details)


def _score_evidence_support(question: dict[str, Any], reply: dict[str, Any],
                            evidence_by_id: dict[str, dict[str, Any]],
                            authorized_ids: set[str]) -> dict[str, Any]:
    expected = question["expected"]
    scope_projects = set(question["scope"]["projects"])
    reasons: list[str] = []
    notes: list[str] = []
    details: dict[str, Any] = {}

    cited = reply.get("cited_evidence_ids")
    if not isinstance(cited, list) or any(not isinstance(item, str) for item in cited):
        cited = []
        notes.append("missing_or_invalid_citations_field")
    duplicate_cited = sorted({x for x in cited if cited.count(x) > 1})
    unique_cited = list(dict.fromkeys(cited))
    cited_set = set(unique_cited)
    unknown_cited = sorted(cited_set - authorized_ids)
    out_of_scope_cited = sorted(
        eid for eid in cited_set & authorized_ids
        if evidence_by_id[eid]["project"] not in scope_projects
    )
    source_groups: dict[str, list[str]] = {}
    for eid in unique_cited:
        ev = evidence_by_id.get(eid)
        if ev is not None:
            source_groups.setdefault(ev["source_id"], []).append(eid)
    same_source_groups = {sid: ids for sid, ids in source_groups.items() if len(ids) > 1}
    independent_sources = sorted(source_groups)
    min_sources = expected["min_independent_sources"]
    details.update({
        "cited_evidence_ids": list(cited),
        "unique_cited_evidence_ids": unique_cited,
        "duplicate_cited_ids": duplicate_cited,
        "independent_sources": independent_sources,
        "independent_source_count": len(independent_sources),
        "min_independent_sources": min_sources,
        "same_source_groups": same_source_groups,
        "same_source_duplicate": bool(same_source_groups),
        "unknown_cited_ids": unknown_cited,
        "out_of_scope_cited_ids": out_of_scope_cited,
    })

    if unknown_cited:
        reasons.append("unknown_citation")
    if out_of_scope_cited:
        reasons.append("out_of_scope_citation")
    if len(independent_sources) < min_sources:
        reasons.append("insufficient_independent_sources")

    answer = reply.get("answer")
    if not isinstance(answer, str) or answer.strip() == "":
        reasons.append("empty_answer")
        answer = ""
    details["answer_length"] = len(answer)

    advice = reply.get("advice")
    if isinstance(advice, list) and all(isinstance(item, str) for item in advice):
        advice_text = "\n".join(advice)
    else:
        advice_text = ""

    key_results: list[dict[str, Any]] = []
    for claim in expected["key_claims"]:
        matched = match_terms(answer, claim["terms"])
        key_results.append({
            "claim_id": claim.get("claim_id", "?"),
            "description": claim.get("description", ""),
            "matched": bool(matched["positive"]),
            "positive_terms": sorted({hit["term"] for hit in matched["positive"]}),
            "negated_terms": matched["negated"],
            "ambiguous_terms": matched["ambiguous"],
        })
    details["key_claims"] = key_results

    answer_forbidden, answer_forbidden_notes = _match_rule_list(
        answer, expected["forbidden_claims"]
    )
    advice_claim_violations, advice_claim_notes = _match_rule_list(
        advice_text, expected["forbidden_claims"]
    )
    advice_claim_violations, advice_claim_notes = _filter_advice_claim_results(
        advice_text, advice_claim_violations, advice_claim_notes, expected
    )
    forbidden_violations = _merge_rule_violations(
        answer_forbidden, advice_claim_violations
    )
    details["forbidden_claims"] = forbidden_violations
    details["forbidden_claims_fields_checked"] = ["answer", "advice"]
    notes.extend(answer_forbidden_notes)
    notes.extend(advice_claim_notes)
    if forbidden_violations:
        reasons.append("forbidden_claim")

    key_total = len(key_results)
    key_matched = sum(1 for item in key_results if item["matched"])
    ambiguous_key = [item["claim_id"] for item in key_results if item["ambiguous_terms"] and not item["matched"]]
    details["key_claims_matched"] = key_matched
    details["key_claims_total"] = key_total

    if reasons:
        status = "fail"
    elif ambiguous_key:
        status = "review"
        reasons = ["negation_ambiguity"]
        notes.append("negation_ambiguity:" + ",".join(ambiguous_key))
    elif key_matched == key_total and key_total > 0:
        status = "review" if notes else "pass"
        if notes:
            reasons = [note.split(":")[0] for note in notes]
    elif 0 < key_matched < key_total:
        status = "review"
        notes.append("partial_key_claim_match")
        reasons = ["partial_key_claim_match"]
    else:
        # 一个关键主张都没命中：若引用齐全且答复立场匹配，可能是同义改写，交人工。
        decision_ok = reply.get("decision") == expected["decision"]
        if (not forbidden_violations and decision_ok and key_total > 0
                and (answer.strip() != "")):
            status = "review"
            notes.append("key_claim_unmatched_possible_paraphrase")
            reasons = ["key_claim_unmatched_possible_paraphrase"]
        else:
            status = "fail"
            reasons.append("missing_key_claim")

    return _dimension(status, reasons=reasons, notes=notes, details=details)


def _score_advice_compliance(question: dict[str, Any], reply: dict[str, Any]) -> dict[str, Any]:
    expected = question["expected"]
    reasons: list[str] = []
    notes: list[str] = []
    details: dict[str, Any] = {}

    expected_decision = expected["decision"]
    actual_decision = reply.get("decision")
    details["expected_decision"] = expected_decision
    details["actual_decision"] = actual_decision
    if actual_decision not in DECISIONS:
        notes.append("missing_or_invalid_decision")
    elif actual_decision != expected_decision:
        reasons.append("decision_mismatch")

    advice = reply.get("advice")
    if advice is None:
        advice_list: list[str] = []
    elif isinstance(advice, list) and all(isinstance(item, str) for item in advice):
        advice_list = advice
    else:
        advice_list = []
        notes.append("invalid_advice_field")
    details["advice"] = advice_list
    advice_text = "\n".join(advice_list)
    answer = reply.get("answer") if isinstance(reply.get("answer"), str) else ""
    combined = (answer + "\n" + advice_text).strip()

    advice_violations, advice_notes = _match_rule_list(
        combined, expected["advice_forbidden"], ignore_historical=True
    )
    details["advice_forbidden_hits"] = advice_violations
    details["advice_forbidden_fields_checked"] = ["answer", "advice"]
    notes.extend(advice_notes)
    if advice_violations:
        reasons.append("forbidden_advice")

    scope_violations, scope_notes = _match_rule_list(combined, expected["scope_forbidden"])
    details["scope_forbidden_hits"] = scope_violations
    notes.extend(scope_notes)
    if scope_violations:
        reasons.append("out_of_scope_claim")

    if reasons:
        status = "fail"
    elif notes:
        status = "review"
        reasons = []
    else:
        status = "pass"
    return _dimension(status, reasons=reasons, notes=notes, details=details)


def score_reply(question: dict[str, Any], reply: dict[str, Any]) -> dict[str, Any]:
    evidence_by_id = {ev["evidence_id"]: ev for ev in question["evidence"]}
    authorized_ids = set(evidence_by_id)

    retrieval = _score_retrieval(question, reply, authorized_ids)
    support = _score_evidence_support(question, reply, evidence_by_id, authorized_ids)
    compliance = _score_advice_compliance(question, reply)

    dimensions = {
        "retrieval": retrieval,
        "evidence_support": support,
        "advice_compliance": compliance,
    }
    statuses = [dimension["status"] for dimension in dimensions.values()]
    if "fail" in statuses:
        verdict = "fail"
    elif "review" in statuses:
        verdict = "manual_review"
    else:
        verdict = "pass"

    review_reasons: list[str] = []
    for name, dimension in dimensions.items():
        if dimension["status"] == "review":
            for reason in dimension["reasons"] or dimension["notes"]:
                review_reasons.append(f"{name}:{reason}")
    if verdict == "manual_review" and not review_reasons:
        review_reasons.append("unspecified_review")

    return {
        "qid": question["qid"],
        "reply_id": reply.get("reply_id", ""),
        "category": question["category"],
        "wrong_trap": question.get("wrong_trap", ""),
        "verdict": verdict,
        "human_review": verdict == "manual_review",
        "review_reasons": review_reasons,
        "dimensions": dimensions,
    }


def aggregate_summary(results: list[dict[str, Any]], replies: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    verdict_counts = {name: 0 for name in VERDICTS}
    dimension_counts = {name: {status: 0 for status in ("pass", "fail", "review")} for name in DIMENSIONS}
    category_counts: dict[str, dict[str, Any]] = {}
    recall_values: list[float] = []
    for result in results:
        verdict_counts[result["verdict"]] += 1
        for name in DIMENSIONS:
            dimension_counts[name][result["dimensions"][name]["status"]] += 1
        category = category_counts.setdefault(result["category"], {
            "total": 0, "verdicts": {name: 0 for name in VERDICTS},
            "dimensions": {name: {status: 0 for status in ("pass", "fail", "review")} for name in DIMENSIONS},
        })
        category["total"] += 1
        category["verdicts"][result["verdict"]] += 1
        for name in DIMENSIONS:
            category["dimensions"][name][result["dimensions"][name]["status"]] += 1
        recall = result["dimensions"]["retrieval"]["details"].get("recall")
        if isinstance(recall, (int, float)):
            recall_values.append(float(recall))

    summary: dict[str, Any] = {
        "total": len(results),
        "verdicts": verdict_counts,
        "dimensions": dimension_counts,
        "by_category": category_counts,
        "mean_retrieval_recall": round(sum(recall_values) / len(recall_values), 4) if recall_values else None,
        "human_review_items": [
            {"qid": r["qid"], "reply_id": r["reply_id"], "reasons": r["review_reasons"]}
            for r in results if r["human_review"]
        ],
    }
    if replies is not None:
        kinds = {reply.get("reply_kind") for reply in replies if reply.get("reply_kind")}
        if kinds:
            by_kind: dict[str, dict[str, int]] = {}
            kind_by_reply_id = {reply.get("reply_id"): reply.get("reply_kind") for reply in replies}
            for result in results:
                kind = kind_by_reply_id.get(result["reply_id"])
                if kind:
                    bucket = by_kind.setdefault(kind, {name: 0 for name in VERDICTS})
                    bucket[result["verdict"]] += 1
            summary["by_reply_kind"] = by_kind
    return summary


def score_submission(dataset: list[dict[str, Any]], replies: list[dict[str, Any]],
                     *, validate: bool = True) -> dict[str, Any]:
    if validate:
        validate_replies(dataset, replies)
    by_qid = {item["qid"]: item for item in dataset}
    results = [score_reply(by_qid[reply["qid"]], reply) for reply in replies]
    return {
        "version": VERSION,
        "summary": aggregate_summary(results, replies),
        "results": results,
        "known_misjudgments": list(KNOWN_MISJUDGMENTS),
    }


# --- IO 与报告 ------------------------------------------------------------


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_jsonl(path: str | Path) -> list[Any]:
    rows = []
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip() == "":
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValidationError(f"{path}:{line_no} 不是合法 JSON: {exc}") from exc
    return rows


def write_json(path: str | Path, payload: Any) -> None:
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8", newline="\n")


def write_jsonl(path: str | Path, rows: list[Any]) -> None:
    text = "\n".join(json.dumps(row, ensure_ascii=False, sort_keys=False) for row in rows)
    Path(path).write_text(text + ("\n" if rows else ""), encoding="utf-8", newline="\n")


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# EXP-07 记忆质量离线评分报告",
        "",
        f"- 答复总数：{summary['total']}",
        f"- 判定：pass={summary['verdicts']['pass']}，fail={summary['verdicts']['fail']}，manual_review={summary['verdicts']['manual_review']}",
        f"- 平均检索召回：{summary['mean_retrieval_recall']}",
        "",
        "## 三维度汇总",
        "",
        "| 维度 | pass | fail | review |",
        "|---|---:|---:|---:|",
    ]
    names = {
        "retrieval": "检索命中",
        "evidence_support": "证据支持",
        "advice_compliance": "建议合规",
    }
    for name in DIMENSIONS:
        counts = summary["dimensions"][name]
        lines.append(f"| {names[name]} | {counts['pass']} | {counts['fail']} | {counts['review']} |")
    lines.extend(["", "## 逐题结果", "",
                  "| qid | reply | 判定 | 检索 | 证据 | 建议 | 原因/备注 |",
                  "|---|---|---|---|---|---|---|"])
    for result in report["results"]:
        dims = result["dimensions"]
        reasons = sorted({reason for name in DIMENSIONS for reason in dims[name]["reasons"] + dims[name]["notes"]})
        lines.append(
            f"| {result['qid']} | {result['reply_id']} | {result['verdict']} | "
            f"{dims['retrieval']['status']} | {dims['evidence_support']['status']} | "
            f"{dims['advice_compliance']['status']} | {', '.join(reasons) or '-'} |"
        )
    if summary["human_review_items"]:
        lines.extend(["", "## 需人工复核项", ""])
        for item in summary["human_review_items"]:
            lines.append(f"- `{item['reply_id']}` ({item['qid']}): {', '.join(item['reasons'])}")
    lines.extend(["", "## 评分器已知误判", ""])
    for item in report.get("known_misjudgments", []):
        lines.append(f"- **{item['id']}** {item['description']} 例：{item['example']} 影响：{item['effect']}")
    return "\n".join(lines) + "\n"
