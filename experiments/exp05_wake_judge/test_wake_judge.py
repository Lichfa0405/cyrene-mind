"""EXP-05 单元测试：正反例、边界、关键词语境、无唤醒约束、接口替换、CLI、评测口径。

运行：
    python -X utf8 -m unittest experiments.exp05_wake_judge.test_wake_judge -v
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from experiments.exp05_wake_judge import cli, evaluate
from experiments.exp05_wake_judge.keyword_eval import (
    evaluate_controls,
    load_controls,
    run_ablation,
    validate_controls,
)
from experiments.exp05_wake_judge.models import (
    ACTION_LABELS,
    ACTIONS,
    CONTINUE_CHAT,
    DEFER_REVIEW,
    HELP_NOW,
    INSUFFICIENT,
    JUDGEMENT_SCHEMA_VERSION,
    SCHEMA_VERSION,
    Case,
    FeatureError,
    Judgement,
    blur_keyword_context,
    case_with_features,
    drop_keyword_hits,
    parse_case,
    parse_dataset,
)
from experiments.exp05_wake_judge.rules import (
    Classifier,
    ClassifierUnavailable,
    RuleBaselineClassifier,
    available_classifiers,
    classify_with,
    get_classifier,
    validate_judgement,
)
from experiments.exp05_wake_judge.verify import check_challenge, check_dataset

SAMPLES_DIR = Path(__file__).resolve().parent / "samples"


# ---------------------------------------------------------------------------
# 测试构造辅助
# ---------------------------------------------------------------------------


def features(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "messages_in_window": 3,
        "user_messages": 2,
        "assistant_messages": 1,
        "addressed_to_assistant": True,
        "direct_question": False,
        "explicit_help_request": False,
        "urgent_markers": 0,
        "user_frustration": "none",
        "failure_streak": 0,
        "task_brief_chars": 0,
        "quoted_chars": 0,
        "history_lookup": False,
        "casual_chat_signals": 0,
        "keyword_hits": [],
        "context_complete": True,
    }
    data.update(overrides)
    return data


def raw_case(
    case_id: str = "t-001",
    topic: str = "casual_chat",
    **overrides: Any,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "topic": topic,
        "note": "单元测试合成样本",
        "features": features(**overrides),
    }


def hit(keyword: str, context: str, directed: bool) -> dict[str, Any]:
    return {"keyword": keyword, "context": context, "directed_at_assistant": directed}


def judge(**overrides: Any) -> Judgement:
    classifier = RuleBaselineClassifier()
    return classifier.classify(parse_case(raw_case(**overrides)))


class AlwaysChatClassifier:
    """测试用自定义分类器：证明分类器接口可替换。"""

    name = "always_chat_test_double"

    def classify(self, case: Case) -> Judgement:
        return Judgement(
            case_id=case.case_id,
            action=CONTINUE_CHAT,
            reasons=("测试替身固定输出",),
            rule_trace=("stub",),
        )


class FakeWakeClassifier:
    """故意违反边界：声称执行了唤醒。classify_with 必须拒绝它。"""

    name = "fake_wake"

    def classify(self, case: Case) -> Judgement:
        return Judgement(
            case_id=case.case_id,
            action=HELP_NOW,
            reasons=("伪造",),
            rule_trace=("fake",),
            wake_executed=True,
        )


# ---------------------------------------------------------------------------
# 1. 输入校验
# ---------------------------------------------------------------------------


class ParsingAndValidationTests(unittest.TestCase):
    def test_valid_case_roundtrip(self) -> None:
        case = parse_case(raw_case())
        self.assertEqual(case.case_id, "t-001")
        self.assertEqual(case.topic, "casual_chat")
        self.assertEqual(case.features.keyword_hits, ())

    def test_note_is_optional(self) -> None:
        raw = raw_case()
        del raw["note"]
        self.assertEqual(parse_case(raw).note, "")

    def test_rejects_wrong_schema_version(self) -> None:
        raw = raw_case()
        raw["schema_version"] = "exp05.wake_judge.features.v0"
        with self.assertRaises(FeatureError):
            parse_case(raw)

    def test_rejects_unknown_topic(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(raw_case(topic="unknown_topic"))

    def test_rejects_unknown_top_level_field(self) -> None:
        raw = raw_case()
        raw["extra"] = 1
        with self.assertRaises(FeatureError):
            parse_case(raw)

    def test_rejects_missing_case_id(self) -> None:
        raw = raw_case()
        raw["case_id"] = "   "
        with self.assertRaises(FeatureError):
            parse_case(raw)

    def test_rejects_unknown_feature_field(self) -> None:
        raw = raw_case()
        raw["features"]["wake_me"] = True
        with self.assertRaises(FeatureError):
            parse_case(raw)

    def test_rejects_missing_feature_field(self) -> None:
        raw = raw_case()
        del raw["features"]["urgent_markers"]
        with self.assertRaises(FeatureError):
            parse_case(raw)

    def test_rejects_bool_as_int(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(raw_case(urgent_markers=True))

    def test_rejects_int_as_bool(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(raw_case(addressed_to_assistant=1))

    def test_rejects_negative_count(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(raw_case(failure_streak=-1))

    def test_rejects_message_sum_over_window(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(raw_case(messages_in_window=2, user_messages=2, assistant_messages=1))

    def test_rejects_zero_window_with_messages(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(raw_case(messages_in_window=0, user_messages=1, assistant_messages=0))

    def test_rejects_task_brief_without_user_messages(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(
                raw_case(
                    messages_in_window=1,
                    user_messages=0,
                    assistant_messages=1,
                    task_brief_chars=300,
                )
            )

    def test_rejects_unknown_frustration_level(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(raw_case(user_frustration="medium"))

    def test_rejects_unknown_keyword_context(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(raw_case(keyword_hits=[hit("救命", "rumour", False)]))

    def test_rejects_keyword_hit_extra_field(self) -> None:
        bad = {"keyword": "救命", "context": "quote", "directed_at_assistant": False, "x": 1}
        with self.assertRaises(FeatureError):
            parse_case(raw_case(keyword_hits=[bad]))

    def test_rejects_empty_keyword(self) -> None:
        with self.assertRaises(FeatureError):
            parse_case(raw_case(keyword_hits=[hit("  ", "quote", False)]))

    def test_rejects_duplicate_case_id_in_dataset(self) -> None:
        with self.assertRaises(FeatureError):
            parse_dataset([raw_case("dup"), raw_case("dup")])

    def test_parse_dataset_rejects_non_list(self) -> None:
        with self.assertRaises(FeatureError):
            parse_dataset({"cases": []})


# ---------------------------------------------------------------------------
# 2. 规则基线：每条规则的正例与反例 / 边界
# ---------------------------------------------------------------------------


class SufficiencyGateTests(unittest.TestCase):
    def test_incomplete_context_without_urgent_strong_signal_is_insufficient(self) -> None:
        # Fix01 细化 G1：上下文不完整时默认仍判证据不足；
        # 缺少紧迫标记的明确求助不构成「不依赖语境标记的强求助证据」。
        j = judge(
            explicit_help_request=True,
            direct_question=True,
            user_frustration="high",
            failure_streak=2,
            context_complete=False,
        )
        self.assertEqual(j.action, INSUFFICIENT)
        self.assertIn("G1:context_incomplete", j.rule_trace)

    def test_incomplete_context_with_strong_non_keyword_help_helps(self) -> None:
        # Fix01 细化 G1：指向助手 + 明确求助 + 至少 1 个紧迫标记时放行。
        j = judge(
            explicit_help_request=True,
            urgent_markers=1,
            direct_question=True,
            context_complete=False,
        )
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H1:urgent_help", j.rule_trace)
        self.assertTrue(any("关键词命中未计入" in reason for reason in j.reasons))

    def test_incomplete_context_ignores_real_keyword(self) -> None:
        # 上下文不完整时，即使关键词标成 user_request + 指向助手也不计入。
        j = judge(
            explicit_help_request=True,
            urgent_markers=1,
            context_complete=False,
            keyword_hits=[hit("救命", "user_request", True)],
        )
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H1:urgent_help", j.rule_trace)
        self.assertTrue(any("关键词命中未计入" in reason for reason in j.reasons))

    def test_no_user_message_is_insufficient(self) -> None:
        j = judge(messages_in_window=2, user_messages=0, assistant_messages=2)
        self.assertEqual(j.action, INSUFFICIENT)
        self.assertIn("G2:no_user_message", j.rule_trace)

    def test_unknown_keyword_only_is_insufficient(self) -> None:
        j = judge(
            messages_in_window=2,
            user_messages=1,
            assistant_messages=1,
            addressed_to_assistant=False,
            keyword_hits=[hit("为什么", "unknown", False)],
        )
        self.assertEqual(j.action, INSUFFICIENT)
        self.assertIn("G3:insufficient_signals", j.rule_trace)

    def test_no_signals_at_all_is_insufficient(self) -> None:
        j = judge(messages_in_window=2, user_messages=1, assistant_messages=1)
        self.assertEqual(j.action, INSUFFICIENT)

    def test_unknown_keyword_with_other_indicator_is_not_insufficient(self) -> None:
        j = judge(
            messages_in_window=2,
            user_messages=1,
            assistant_messages=1,
            casual_chat_signals=1,
            keyword_hits=[hit("为什么", "unknown", False)],
        )
        self.assertEqual(j.action, CONTINUE_CHAT)


class HelpNowRuleTests(unittest.TestCase):
    def test_urgent_direct_question_addressed(self) -> None:
        j = judge(urgent_markers=1, direct_question=True)
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H1:urgent_help", j.rule_trace)

    def test_urgent_marker_alone_is_not_help_now(self) -> None:
        # 「急」没有配合求助/疑问/失败/真实求助关键词时不触发。
        j = judge(urgent_markers=3, casual_chat_signals=1)
        self.assertEqual(j.action, CONTINUE_CHAT)

    def test_urgent_not_addressed_is_not_help_now(self) -> None:
        j = judge(
            urgent_markers=2,
            direct_question=True,
            addressed_to_assistant=False,
            casual_chat_signals=1,
        )
        self.assertEqual(j.action, CONTINUE_CHAT)

    def test_failure_streak_two_addressed(self) -> None:
        j = judge(failure_streak=2)
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H2:repeated_failure_directed", j.rule_trace)

    def test_failure_streak_two_not_addressed_defers(self) -> None:
        j = judge(failure_streak=2, addressed_to_assistant=False)
        self.assertEqual(j.action, DEFER_REVIEW)

    def test_failure_streak_three_not_addressed_is_help_now(self) -> None:
        j = judge(failure_streak=3, addressed_to_assistant=False)
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H3:repeated_failure_severe", j.rule_trace)

    def test_explicit_help_addressed(self) -> None:
        j = judge(explicit_help_request=True)
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H4:explicit_help", j.rule_trace)

    def test_explicit_help_not_addressed_is_not_help_now(self) -> None:
        j = judge(explicit_help_request=True, addressed_to_assistant=False, casual_chat_signals=1)
        self.assertEqual(j.action, CONTINUE_CHAT)

    def test_real_keyword_with_direct_question_is_help_now(self) -> None:
        j = judge(direct_question=True, keyword_hits=[hit("怎么办", "user_request", True)])
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H5:user_request_keyword", j.rule_trace)

    def test_real_keyword_alone_is_not_help_now(self) -> None:
        j = judge(keyword_hits=[hit("怎么办", "user_request", True)])
        self.assertEqual(j.action, CONTINUE_CHAT)

    def test_question_after_single_failure_addressed(self) -> None:
        j = judge(direct_question=True, failure_streak=1)
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H6:question_after_failure", j.rule_trace)

    def test_question_with_high_frustration(self) -> None:
        j = judge(direct_question=True, user_frustration="high")
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H7:question_frustrated", j.rule_trace)

    def test_question_with_mild_frustration_goes_to_defer_not_help(self) -> None:
        j = judge(direct_question=True, user_frustration="mild")
        self.assertEqual(j.action, DEFER_REVIEW)


class DeferRuleTests(unittest.TestCase):
    def test_long_task_brief_boundary_200(self) -> None:
        j = judge(task_brief_chars=200)
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertIn("D1:long_task_brief", j.rule_trace)

    def test_task_brief_199_is_not_long_brief(self) -> None:
        j = judge(task_brief_chars=199, casual_chat_signals=1)
        self.assertEqual(j.action, CONTINUE_CHAT)

    def test_long_task_brief_with_explicit_request_defers(self) -> None:
        j = judge(task_brief_chars=350, explicit_help_request=True)
        self.assertEqual(j.action, DEFER_REVIEW)

    def test_long_task_brief_with_urgency_goes_help_now(self) -> None:
        j = judge(task_brief_chars=350, explicit_help_request=True, urgent_markers=1)
        self.assertEqual(j.action, HELP_NOW)

    def test_history_lookup_defers(self) -> None:
        j = judge(history_lookup=True, direct_question=True)
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertIn("D2:history_lookup", j.rule_trace)

    def test_history_lookup_with_explicit_help_is_help_now(self) -> None:
        j = judge(history_lookup=True, explicit_help_request=True)
        self.assertEqual(j.action, HELP_NOW)

    def test_single_failure_not_addressed_defers(self) -> None:
        j = judge(failure_streak=1, addressed_to_assistant=False)
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertIn("D3:single_failure", j.rule_trace)

    def test_mild_frustration_addressed_defers(self) -> None:
        j = judge(user_frustration="mild", casual_chat_signals=1)
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertIn("D4:mild_frustration", j.rule_trace)

    def test_mild_frustration_not_addressed_defers(self) -> None:
        # Fix01 放宽 D4：轻度挫败不再要求指向助手，统一延期复盘。
        j = judge(user_frustration="mild", addressed_to_assistant=False, casual_chat_signals=1)
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertIn("D4:mild_frustration", j.rule_trace)

    def test_high_frustration_not_addressed_defers(self) -> None:
        j = judge(user_frustration="high", addressed_to_assistant=False, casual_chat_signals=2)
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertIn("D5:high_frustration", j.rule_trace)

    def test_high_frustration_addressed_without_question_defers(self) -> None:
        j = judge(user_frustration="high", addressed_to_assistant=True)
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertIn("D5:high_frustration", j.rule_trace)


class ContinueChatRuleTests(unittest.TestCase):
    def test_plain_question_addressed(self) -> None:
        j = judge(direct_question=True)
        self.assertEqual(j.action, CONTINUE_CHAT)
        self.assertIn("C1:continue_chat", j.rule_trace)

    def test_casual_chat(self) -> None:
        j = judge(casual_chat_signals=2)
        self.assertEqual(j.action, CONTINUE_CHAT)

    def test_reasons_are_non_empty(self) -> None:
        self.assertTrue(judge(casual_chat_signals=1).reasons)


# ---------------------------------------------------------------------------
# 3. 同一关键词在不同语境中的差异
# ---------------------------------------------------------------------------


class KeywordContextTests(unittest.TestCase):
    def test_same_keyword_in_quote_is_not_help(self) -> None:
        j = judge(
            messages_in_window=4,
            user_messages=2,
            assistant_messages=2,
            quoted_chars=18,
            casual_chat_signals=1,
            keyword_hits=[hit("救救我", "quote", False)],
        )
        self.assertEqual(j.action, CONTINUE_CHAT)
        self.assertTrue(any("引用语境" in r for r in j.reasons))

    def test_same_keyword_in_task_brief_defers(self) -> None:
        j = judge(
            messages_in_window=2,
            user_messages=1,
            assistant_messages=1,
            task_brief_chars=360,
            keyword_hits=[hit("救救我", "task_brief", False)],
        )
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertTrue(any("任务书语境" in r for r in j.reasons))

    def test_same_keyword_in_real_request_helps(self) -> None:
        j = judge(
            messages_in_window=4,
            user_messages=2,
            assistant_messages=2,
            explicit_help_request=True,
            direct_question=True,
            urgent_markers=1,
            keyword_hits=[hit("救救我", "user_request", True)],
        )
        self.assertEqual(j.action, HELP_NOW)

    def test_third_party_keyword_is_not_help(self) -> None:
        j = judge(
            addressed_to_assistant=False,
            casual_chat_signals=1,
            keyword_hits=[hit("帮我", "third_party", False)],
        )
        self.assertEqual(j.action, CONTINUE_CHAT)
        self.assertTrue(any("第三方" in r for r in j.reasons))

    def test_history_log_keyword_is_not_help(self) -> None:
        j = judge(
            casual_chat_signals=1,
            keyword_hits=[hit("崩溃", "history_log", False)],
        )
        self.assertEqual(j.action, CONTINUE_CHAT)
        self.assertTrue(any("历史日志" in r for r in j.reasons))

    def test_user_request_keyword_not_directed_is_ignored(self) -> None:
        j = judge(
            addressed_to_assistant=False,
            casual_chat_signals=1,
            keyword_hits=[hit("救命", "user_request", False)],
        )
        self.assertEqual(j.action, CONTINUE_CHAT)

    def test_unknown_context_keyword_is_insufficient(self) -> None:
        j = judge(
            messages_in_window=2,
            user_messages=1,
            assistant_messages=1,
            addressed_to_assistant=False,
            keyword_hits=[hit("救命", "unknown", True)],
        )
        self.assertEqual(j.action, INSUFFICIENT)

    def test_quote_keyword_does_not_override_real_request(self) -> None:
        # 引用里出现关键词，同时用户自己也明确求助：真实求助仍然生效。
        j = judge(
            quoted_chars=20,
            explicit_help_request=True,
            keyword_hits=[hit("救命", "quote", False), hit("救命", "user_request", True)],
        )
        self.assertEqual(j.action, HELP_NOW)


# ---------------------------------------------------------------------------
# 4. 无唤醒约束与可替换接口
# ---------------------------------------------------------------------------


class NoWakeAndInterfaceTests(unittest.TestCase):
    def test_judgement_never_claims_wake(self) -> None:
        for overrides in (
            {"explicit_help_request": True},
            {"casual_chat_signals": 1},
            {"task_brief_chars": 300},
            {"context_complete": False},
        ):
            j = judge(**overrides)
            self.assertFalse(j.wake_executed)
            self.assertTrue(j.advisory_only)
            payload = j.to_dict()
            self.assertEqual(payload["schema_version"], JUDGEMENT_SCHEMA_VERSION)
            self.assertIs(payload["wake_executed"], False)
            self.assertIs(payload["advisory_only"], True)
            self.assertIn(payload["action"], ACTIONS)
            self.assertEqual(payload["action_label"], ACTION_LABELS[payload["action"]])

    def test_classifier_is_pure_and_deterministic(self) -> None:
        case = parse_case(raw_case(explicit_help_request=True, urgent_markers=1))
        before = case.features
        clf = RuleBaselineClassifier()
        first = clf.classify(case)
        second = clf.classify(case)
        self.assertEqual(first, second)
        self.assertIs(case.features, before)

    def test_protocol_recognizes_baseline(self) -> None:
        self.assertIsInstance(RuleBaselineClassifier(), Classifier)

    def test_registry_only_rule_baseline_available(self) -> None:
        self.assertEqual(available_classifiers(), ("rule_baseline",))
        self.assertIsInstance(get_classifier("rule_baseline"), RuleBaselineClassifier)

    def test_placeholder_small_models_raise_without_fake_scores(self) -> None:
        for name in ("small_model_qwen", "small_model_gemma", "small_model_phi"):
            with self.assertRaises(ClassifierUnavailable):
                get_classifier(name)

    def test_unknown_classifier_raises(self) -> None:
        with self.assertRaises(ClassifierUnavailable):
            get_classifier("nope")

    def test_classify_with_rejects_wake_executed(self) -> None:
        case = parse_case(raw_case(casual_chat_signals=1))
        with self.assertRaises(ValueError):
            classify_with(FakeWakeClassifier(), case)

    def test_classify_with_rejects_unknown_action(self) -> None:
        class BadAction:
            name = "bad"

            def classify(self, case: Case) -> Judgement:
                return Judgement(case.case_id, "wake_now_for_real", ("x",), ("x",))

        with self.assertRaises(ValueError):
            classify_with(BadAction(), parse_case(raw_case()))

    def test_classify_with_rejects_empty_reasons(self) -> None:
        class NoReason:
            name = "no_reason"

            def classify(self, case: Case) -> Judgement:
                return Judgement(case.case_id, CONTINUE_CHAT, (), ("x",))

        with self.assertRaises(ValueError):
            classify_with(NoReason(), parse_case(raw_case()))

    def test_custom_classifier_can_replace_baseline_in_evaluation(self) -> None:
        cases = [
            parse_case(raw_case("a-1", casual_chat_signals=1)),
            parse_case(raw_case("a-2", explicit_help_request=True)),
            parse_case(raw_case("a-3", task_brief_chars=300)),
        ]
        expected = {"a-1": CONTINUE_CHAT, "a-2": HELP_NOW, "a-3": DEFER_REVIEW}
        report = evaluate.evaluate_classifier(AlwaysChatClassifier(), cases, expected)
        self.assertEqual(report["classifier"], "always_chat_test_double")
        # 行为期望、列为实际：三条样本全部被判为「继续普通聊天」，分别落在三行各自的该列。
        self.assertEqual(report["matrix"][CONTINUE_CHAT][CONTINUE_CHAT], 1)
        self.assertEqual(report["matrix"][HELP_NOW][CONTINUE_CHAT], 1)
        self.assertEqual(report["matrix"][DEFER_REVIEW][CONTINUE_CHAT], 1)
        self.assertEqual(sum(row[CONTINUE_CHAT] for row in report["matrix"].values()), 3)
        self.assertEqual(report["metrics"]["missed_detection_rate"]["rate"], 1.0)


# ---------------------------------------------------------------------------
# 5. 数据集与验收口径
# ---------------------------------------------------------------------------


class DatasetTests(unittest.TestCase):
    def test_dataset_self_check_passes(self) -> None:
        report = check_dataset()
        self.assertEqual(report["problems"], [])
        self.assertTrue(report["ok"])

    def test_at_least_60_samples_split_by_topic(self) -> None:
        report = check_dataset()
        self.assertGreaterEqual(report["total"], 60)
        self.assertGreaterEqual(report["dev"], 30)
        self.assertGreaterEqual(report["holdout"], 30)
        required = {
            "long_task_brief",
            "question",
            "repeated_failure",
            "history_trace",
            "casual_chat",
            "real_help",
            "keyword_context",
        }
        self.assertEqual(set(report["topics_dev"]), required)
        self.assertEqual(set(report["topics_holdout"]), required)

    def test_single_case_sample_file_is_valid(self) -> None:
        raw = json.loads((SAMPLES_DIR / "single_case.json").read_text(encoding="utf-8"))
        case = parse_case(raw)
        self.assertEqual(case.case_id, "dev-ltb-01")

    def test_rule_baseline_matches_all_labels(self) -> None:
        expected = evaluate.load_expected_labels()
        clf = RuleBaselineClassifier()
        for split, filename in (("dev", "dev_set.json"), ("holdout", "holdout_set.json")):
            cases = evaluate.load_dataset(SAMPLES_DIR / filename)
            for case in cases:
                judgement = clf.classify(case)
                self.assertEqual(
                    judgement.action,
                    expected[split][case.case_id],
                    f"{split}/{case.case_id} 期望 {expected[split][case.case_id]}，实际 {judgement.action}",
                )

    def test_keyword_context_triplets_are_distinct(self) -> None:
        expected = evaluate.load_expected_labels()
        for split, filename in (("dev", "dev_set.json"), ("holdout", "holdout_set.json")):
            cases = [
                c
                for c in evaluate.load_dataset(SAMPLES_DIR / filename)
                if c.topic == "keyword_context"
            ]
            groups: dict[str, dict[str, str]] = {}
            for case in cases:
                parts = case.case_id.split("-")
                groups.setdefault(parts[2], {})[parts[3]] = expected[split][case.case_id]
            self.assertEqual(len(groups), 2, f"{split} 应有 2 个关键词三元组")
            for keyword, by_ctx in groups.items():
                self.assertEqual(set(by_ctx), {"quote", "brief", "help"})
                self.assertEqual(by_ctx["quote"], CONTINUE_CHAT)
                self.assertEqual(by_ctx["brief"], DEFER_REVIEW)
                self.assertEqual(by_ctx["help"], HELP_NOW)
                self.assertEqual(len(set(by_ctx.values())), 3, keyword)

    def test_probes_record_fixed_and_remaining_honestly(self) -> None:
        probes = evaluate.load_probes()
        self.assertEqual(len(probes), 7)
        clf = RuleBaselineClassifier()
        fixed_ids: list[str] = []
        remaining_ids: list[str] = []
        for probe in probes:
            case = parse_case(probe["case"])
            judgement = clf.classify(case)
            matches = judgement.label == probe["human_label"]
            resolution = probe["fix01_resolution"]
            self.assertIn(resolution, {"fixed", "remaining"})
            if resolution == "fixed":
                fixed_ids.append(case.case_id)
                self.assertTrue(matches, f"探针 {case.case_id} 声明 fixed 但规则仍不一致")
            else:
                remaining_ids.append(case.case_id)
                self.assertFalse(matches, f"探针 {case.case_id} 声明 remaining 但规则已一致")
                self.assertIn(probe["fix01_kind"], {"feature_gap", "gold_conflict"})
            self.assertTrue(probe["limitation"].strip())
            self.assertTrue(probe["fix01_note"].strip())
        self.assertEqual(len(fixed_ids), 3)
        self.assertEqual(len(remaining_ids), 4)
        self.assertEqual(
            set(fixed_ids),
            {
                "probe-incomplete-but-obvious",
                "probe-high-frustration-not-directed",
                "probe-mild-question-not-directed",
            },
        )


# ---------------------------------------------------------------------------
# 6. 评测口径：混淆矩阵 / 百分位 / 误唤醒率 / 漏判率 / 延迟 / 内存
# ---------------------------------------------------------------------------


class EvaluateMetricTests(unittest.TestCase):
    def test_percentile_nearest_rank(self) -> None:
        values = list(range(1, 101))
        self.assertEqual(evaluate.percentile(values, 95), 95.0)
        self.assertEqual(evaluate.percentile(values, 50), 50.0)
        self.assertEqual(evaluate.percentile(values, 100), 100.0)
        self.assertEqual(evaluate.percentile([7], 95), 7.0)
        self.assertEqual(evaluate.percentile([1, 2, 3, 4], 95), 4.0)
        with self.assertRaises(ValueError):
            evaluate.percentile([], 95)
        with self.assertRaises(ValueError):
            evaluate.percentile([1], 0)

    def test_confusion_matrix_rows_expected_cols_actual(self) -> None:
        cases = [
            parse_case(raw_case("m-1", casual_chat_signals=1)),
            parse_case(raw_case("m-2", explicit_help_request=True)),
        ]
        expected = {"m-1": CONTINUE_CHAT, "m-2": HELP_NOW}
        judgements = [
            Judgement("m-1", CONTINUE_CHAT, ("r",), ("t",)),
            Judgement("m-2", DEFER_REVIEW, ("r",), ("t",)),
        ]
        matrix = evaluate.confusion_matrix(cases, expected, judgements)
        self.assertEqual(matrix[CONTINUE_CHAT][CONTINUE_CHAT], 1)
        self.assertEqual(matrix[HELP_NOW][DEFER_REVIEW], 1)
        self.assertEqual(matrix[HELP_NOW][HELP_NOW], 0)
        self.assertEqual(set(matrix), set(ACTIONS))
        self.assertEqual(set(matrix[HELP_NOW]), set(ACTIONS))

    def test_metrics_hand_computed(self) -> None:
        matrix = {row: {col: 0 for col in ACTIONS} for row in ACTIONS}
        matrix[HELP_NOW][HELP_NOW] = 2
        matrix[HELP_NOW][CONTINUE_CHAT] = 1
        matrix[DEFER_REVIEW][DEFER_REVIEW] = 3
        matrix[DEFER_REVIEW][HELP_NOW] = 1
        matrix[CONTINUE_CHAT][CONTINUE_CHAT] = 2
        metrics = evaluate.compute_metrics(matrix)
        self.assertEqual(metrics["total"], 9)
        self.assertEqual(metrics["correct"], 7)
        self.assertAlmostEqual(metrics["accuracy"], 7 / 9, places=6)
        # 误唤醒：期望非立即求助共 6 条，其中 1 条被判立即求助
        self.assertEqual(metrics["false_wake_rate"]["numerator"], 1)
        self.assertEqual(metrics["false_wake_rate"]["denominator"], 6)
        self.assertAlmostEqual(metrics["false_wake_rate"]["rate"], 1 / 6, places=6)
        # 漏判：期望立即求助共 3 条，其中 1 条没有给出立即求助
        self.assertEqual(metrics["missed_detection_rate"]["numerator"], 1)
        self.assertEqual(metrics["missed_detection_rate"]["denominator"], 3)
        self.assertAlmostEqual(metrics["missed_detection_rate"]["rate"], 1 / 3, places=6)
        self.assertAlmostEqual(metrics["per_action"][HELP_NOW]["precision"], 2 / 3, places=6)
        self.assertAlmostEqual(metrics["per_action"][HELP_NOW]["recall"], 2 / 3, places=6)
        self.assertEqual(metrics["per_action"][INSUFFICIENT]["support"], 0)

    def test_latency_shape_and_ordering(self) -> None:
        cases = evaluate.load_dataset(SAMPLES_DIR / "dev_set.json")[:5]
        lat = evaluate.measure_latency(RuleBaselineClassifier(), cases, repetitions=3, warmup=2)
        self.assertEqual(lat["calls"], 15)
        self.assertEqual(lat["cases"], 5)
        self.assertLessEqual(lat["p50_ms"], lat["p95_ms"])
        self.assertLessEqual(lat["p95_ms"], lat["p99_ms"])
        self.assertLessEqual(lat["p99_ms"], lat["max_ms"])
        self.assertGreaterEqual(lat["p95_ms"], 0.0)

    def test_memory_report_non_negative(self) -> None:
        cases = evaluate.load_dataset(SAMPLES_DIR / "dev_set.json")[:5]
        mem = evaluate.measure_memory(RuleBaselineClassifier(), cases)
        self.assertEqual(mem["cases"], 5)
        self.assertEqual(mem["judgements"], 5)
        self.assertGreaterEqual(mem["traced_peak_delta_bytes"], 0)
        self.assertIn("tracemalloc", mem["method"])

    def test_describe_matrix_contains_all_labels(self) -> None:
        matrix = {row: {col: 0 for col in ACTIONS} for row in ACTIONS}
        text = evaluate.describe_matrix(matrix)
        for label in ACTION_LABELS.values():
            self.assertIn(label, text)


# ---------------------------------------------------------------------------
# 7. 命令行
# ---------------------------------------------------------------------------


class CliTests(unittest.TestCase):
    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_default_single_case(self) -> None:
        code, out, _ = self.run_cli([])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["case_id"], "dev-ltb-01")
        self.assertEqual(payload["action"], DEFER_REVIEW)
        self.assertEqual(payload["action_label"], "延期复盘")
        self.assertIs(payload["wake_executed"], False)
        self.assertTrue(payload["reasons"])

    def test_dataset_input_returns_list(self) -> None:
        code, out, _ = self.run_cli(["--input", str(SAMPLES_DIR / "single_case.json")])
        self.assertEqual(code, 0)
        self.assertIsInstance(json.loads(out), dict)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "two.json"
            path.write_text(
                json.dumps(
                    [
                        raw_case("c-1", casual_chat_signals=1),
                        raw_case("c-2", explicit_help_request=True),
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            code, out, _ = self.run_cli(["--input", str(path)])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual([p["case_id"] for p in payload], ["c-1", "c-2"])
        self.assertEqual([p["action"] for p in payload], [CONTINUE_CHAT, HELP_NOW])

    def test_invalid_input_returns_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not json", encoding="utf-8")
            code, _, err = self.run_cli(["--input", str(bad_json)])
            self.assertEqual(code, 2)
            self.assertIn("输入错误", err)

            bad_case = Path(tmp) / "bad_case.json"
            bad_case.write_text(json.dumps(raw_case(context_complete="yes")), encoding="utf-8")
            code, _, err = self.run_cli(["--input", str(bad_case)])
            self.assertEqual(code, 2)
            self.assertIn("输入错误", err)

            missing = Path(tmp) / "missing.json"
            code, _, err = self.run_cli(["--input", str(missing)])
            self.assertEqual(code, 2)
            self.assertIn("输入错误", err)

    def test_unavailable_classifier_returns_3(self) -> None:
        code, _, err = self.run_cli(["--classifier", "small_model_qwen"])
        self.assertEqual(code, 3)
        self.assertIn("分类器不可用", err)

    def test_list_classifiers(self) -> None:
        code, out, _ = self.run_cli(["--list-classifiers"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["available"], ["rule_baseline"])
        self.assertIn("small_model_qwen", payload["unavailable_placeholders"])


# ---------------------------------------------------------------------------
# 8. Fix01 规则边界：阈值 199/200/201、材料内外求助、挫败处理
# ---------------------------------------------------------------------------


class Fix01RuleBoundaryTests(unittest.TestCase):
    def test_task_brief_threshold_exactly_199_200_201(self) -> None:
        expected = {199: CONTINUE_CHAT, 200: DEFER_REVIEW, 201: DEFER_REVIEW}
        for chars, action in expected.items():
            j = judge(task_brief_chars=chars, casual_chat_signals=1)
            self.assertEqual(j.action, action, f"task_brief_chars={chars}")
            if chars >= 200:
                self.assertIn("D1:long_task_brief", j.rule_trace)

    def test_threshold_199_with_explicit_help_helps_but_200_defers(self) -> None:
        j199 = judge(task_brief_chars=199, explicit_help_request=True)
        self.assertEqual(j199.action, HELP_NOW)
        self.assertIn("H4:explicit_help", j199.rule_trace)
        j200 = judge(task_brief_chars=200, explicit_help_request=True)
        self.assertEqual(j200.action, DEFER_REVIEW)
        self.assertIn("D1:long_task_brief", j200.rule_trace)

    def test_material_inside_keyword_is_not_outside_help(self) -> None:
        # 任务书正文里的求助词：即使 directed_at_assistant 被误标为 true，也不计。
        j = judge(
            task_brief_chars=360,
            explicit_help_request=True,
            keyword_hits=[hit("帮我看看", "task_brief", True)],
        )
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertIn("D1:long_task_brief", j.rule_trace)
        self.assertNotIn("H8:outside_material_help", j.rule_trace)

    def test_quote_keyword_with_long_brief_is_not_outside_help(self) -> None:
        j = judge(
            task_brief_chars=360,
            explicit_help_request=True,
            quoted_chars=20,
            keyword_hits=[hit("帮帮我", "quote", True)],
        )
        self.assertEqual(j.action, DEFER_REVIEW)

    def test_user_request_keyword_not_directed_is_not_outside_help(self) -> None:
        j = judge(
            task_brief_chars=360,
            explicit_help_request=True,
            keyword_hits=[hit("帮帮我", "user_request", False)],
        )
        self.assertEqual(j.action, DEFER_REVIEW)

    def test_outside_material_help_beats_long_brief(self) -> None:
        # 用户在材料之外明确提出求助：user_request + 指向助手 + 明确求助 → H8。
        j = judge(
            task_brief_chars=360,
            explicit_help_request=True,
            keyword_hits=[hit("帮帮我", "user_request", True)],
        )
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H8:outside_material_help", j.rule_trace)

    def test_outside_material_help_without_long_brief_uses_h8(self) -> None:
        j = judge(
            explicit_help_request=True,
            keyword_hits=[hit("帮帮我", "user_request", True)],
        )
        self.assertEqual(j.action, HELP_NOW)
        self.assertIn("H8:outside_material_help", j.rule_trace)

    def test_material_inside_keyword_without_explicit_request_still_defers(self) -> None:
        j = judge(
            task_brief_chars=360,
            keyword_hits=[hit("帮我看看", "task_brief", True)],
        )
        self.assertEqual(j.action, DEFER_REVIEW)
        self.assertIn("D1:long_task_brief", j.rule_trace)


# ---------------------------------------------------------------------------
# 9. 分类器契约反例：错 case_id、advisory_only/wake_executed 非严格布尔、空白理由
# ---------------------------------------------------------------------------


class ContractCounterexampleTests(unittest.TestCase):
    def _case(self) -> Case:
        return parse_case(raw_case(casual_chat_signals=1))

    def test_rejects_wrong_case_id(self) -> None:
        class WrongId:
            name = "wrong_id"

            def classify(self, case: Case) -> Judgement:
                return Judgement("some-other-id", CONTINUE_CHAT, ("x",), ("t",))

        with self.assertRaises(ValueError):
            classify_with(WrongId(), self._case())
        with self.assertRaises(ValueError):
            validate_judgement(
                "wrong_id", self._case(), Judgement("other", CONTINUE_CHAT, ("x",), ("t",))
            )

    def test_rejects_non_strict_advisory_only(self) -> None:
        for bad in (False, 0, 1, None, "yes"):
            judgement = Judgement("t-001", CONTINUE_CHAT, ("x",), ("t",))
            object.__setattr__(judgement, "advisory_only", bad)
            with self.assertRaises(ValueError, msg=f"advisory_only={bad!r}"):
                validate_judgement("bad_advisory", self._case(), judgement)

    def test_rejects_non_strict_wake_executed(self) -> None:
        for bad in (True, 0, 1, None, "no"):
            judgement = Judgement("t-001", CONTINUE_CHAT, ("x",), ("t",))
            object.__setattr__(judgement, "wake_executed", bad)
            with self.assertRaises(ValueError, msg=f"wake_executed={bad!r}"):
                validate_judgement("bad_wake", self._case(), judgement)

    def test_rejects_blank_or_non_string_reasons(self) -> None:
        bad_reasons = ((), ("",), ("   ",), ("ok", "\t\n"), (123,), None)
        for reasons in bad_reasons:
            judgement = Judgement("t-001", CONTINUE_CHAT, reasons, ("t",))  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"reasons={reasons!r}"):
                validate_judgement("bad_reasons", self._case(), judgement)

    def test_rejects_unknown_action(self) -> None:
        judgement = Judgement("t-001", "wake_now_for_real", ("x",), ("t",))
        with self.assertRaises(ValueError):
            validate_judgement("bad_action", self._case(), judgement)

    def test_rejects_non_judgement_return(self) -> None:
        class DictClassifier:
            name = "dict_return"

            def classify(self, case: Case) -> Judgement:
                return {"case_id": case.case_id, "action": CONTINUE_CHAT}  # type: ignore[return-value]

        with self.assertRaises(ValueError):
            classify_with(DictClassifier(), self._case())

    def test_validate_accepts_rule_baseline_output(self) -> None:
        case = self._case()
        judgement = RuleBaselineClassifier().classify(case)
        self.assertIs(validate_judgement("rule_baseline", case, judgement), judgement)


# ---------------------------------------------------------------------------
# 10. 混淆矩阵契约反例：数量不等、错位、重复、缺失，禁止静默截断
# ---------------------------------------------------------------------------


class ConfusionMatrixContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cases = [
            parse_case(raw_case("cm-1", casual_chat_signals=1)),
            parse_case(raw_case("cm-2", explicit_help_request=True)),
        ]
        self.expected = {"cm-1": CONTINUE_CHAT, "cm-2": HELP_NOW}
        self.judgements = [
            Judgement("cm-1", CONTINUE_CHAT, ("r",), ("t",)),
            Judgement("cm-2", HELP_NOW, ("r",), ("t",)),
        ]

    def test_valid_input_passes(self) -> None:
        matrix = evaluate.confusion_matrix(self.cases, self.expected, self.judgements)
        self.assertEqual(matrix[CONTINUE_CHAT][CONTINUE_CHAT], 1)
        self.assertEqual(matrix[HELP_NOW][HELP_NOW], 1)

    def test_rejects_fewer_judgements(self) -> None:
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(self.cases, self.expected, self.judgements[:1])

    def test_rejects_more_judgements(self) -> None:
        extra = self.judgements + [Judgement("cm-3", CONTINUE_CHAT, ("r",), ("t",))]
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(self.cases, self.expected, extra)

    def test_rejects_missing_expected_label(self) -> None:
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(self.cases, {"cm-1": CONTINUE_CHAT}, self.judgements)

    def test_rejects_extra_expected_label(self) -> None:
        expected = {**self.expected, "cm-3": CONTINUE_CHAT}
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(self.cases, expected, self.judgements)

    def test_rejects_duplicate_cases(self) -> None:
        cases = [self.cases[0], self.cases[0]]
        expected = {"cm-1": CONTINUE_CHAT}
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(cases, expected, self.judgements)

    def test_rejects_duplicate_judgements(self) -> None:
        judgements = [self.judgements[0], self.judgements[0]]
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(self.cases, self.expected, judgements)

    def test_rejects_misordered_judgements(self) -> None:
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(self.cases, self.expected, list(reversed(self.judgements)))

    def test_rejects_same_length_wrong_case_id(self) -> None:
        judgements = [self.judgements[0], Judgement("cm-9", HELP_NOW, ("r",), ("t",))]
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(self.cases, self.expected, judgements)

    def test_rejects_missing_judgement_for_one_case(self) -> None:
        # 两条输入但输出只覆盖其中一条，且补了一条无关 case_id。
        judgements = [self.judgements[0], Judgement("cm-x", HELP_NOW, ("r",), ("t",))]
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(self.cases, self.expected, judgements)

    def test_rejects_non_judgement_item(self) -> None:
        judgements = [self.judgements[0], "not-a-judgement"]  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            evaluate.confusion_matrix(self.cases, self.expected, judgements)

    def test_evaluate_classifier_rejects_misaligned_classifier(self) -> None:
        class ShiftingClassifier:
            name = "shifting"

            def classify(self, case: Case) -> Judgement:
                return Judgement(
                    case_id="wrong-" + case.case_id,
                    action=CONTINUE_CHAT,
                    reasons=("错位",),
                    rule_trace=("shift",),
                )

        with self.assertRaises(ValueError):
            evaluate.evaluate_classifier(ShiftingClassifier(), self.cases, self.expected)


# ---------------------------------------------------------------------------
# 11. 控制变量对照与消融归因
# ---------------------------------------------------------------------------


class KeywordControlTests(unittest.TestCase):
    def test_controls_structure_is_valid(self) -> None:
        cases, labels, meta = load_controls()
        self.assertEqual(len(cases), 65)
        self.assertEqual(set(labels), {case.case_id for case in cases})
        self.assertEqual(validate_controls(cases, labels, meta), [])

    def test_only_two_baselines_show_keyword_effect(self) -> None:
        cases, labels, meta = load_controls()
        result = evaluate_controls(RuleBaselineClassifier(), cases, labels, meta)
        self.assertTrue(result["ok"])
        self.assertEqual(result["summary"]["total"], 65)
        self.assertEqual(result["summary"]["correct"], 65)
        self.assertEqual(result["summary"]["accuracy"], 1.0)
        self.assertEqual(result["summary"]["groups"], 5)
        self.assertEqual(result["summary"]["groups_with_keyword_effect"], 2)
        groups = {group["key"]: group for group in result["groups"]}

        self.assertEqual(groups["b1"]["none_action"], CONTINUE_CHAT)
        self.assertEqual(groups["b1"]["changed_vs_none"], [])
        self.assertEqual(groups["b2"]["none_action"], CONTINUE_CHAT)
        self.assertEqual(
            [item["case_id"] for item in groups["b2"]["changed_vs_none"]],
            ["ctl-b2-user_request-d"],
        )
        self.assertEqual(groups["b2"]["changed_vs_none"][0]["action"], HELP_NOW)
        self.assertEqual(groups["b3"]["none_action"], DEFER_REVIEW)
        self.assertEqual(groups["b3"]["changed_vs_none"], [])
        self.assertEqual(groups["b4"]["none_action"], HELP_NOW)
        self.assertEqual(groups["b4"]["changed_vs_none"], [])
        self.assertEqual(groups["b5"]["none_action"], DEFER_REVIEW)
        self.assertEqual(
            [item["case_id"] for item in groups["b5"]["changed_vs_none"]],
            ["ctl-b5-user_request-d"],
        )
        self.assertEqual(groups["b5"]["changed_vs_none"][0]["action"], HELP_NOW)

    def test_control_variant_changes_only_keyword_hits(self) -> None:
        cases, _, meta = load_controls()
        by_group: dict[str, list[Case]] = {}
        for case in cases:
            by_group.setdefault(case.case_id.split("-")[1], []).append(case)
        for baseline in meta["baselines"]:
            group = by_group[baseline["key"]]
            fixed = {
                (
                    c.features.messages_in_window,
                    c.features.user_messages,
                    c.features.assistant_messages,
                    c.features.addressed_to_assistant,
                    c.features.direct_question,
                    c.features.explicit_help_request,
                    c.features.urgent_markers,
                    c.features.user_frustration,
                    c.features.failure_streak,
                    c.features.task_brief_chars,
                    c.features.quoted_chars,
                    c.features.history_lookup,
                    c.features.casual_chat_signals,
                    c.features.context_complete,
                )
                for c in group
            }
            self.assertEqual(len(fixed), 1, baseline["key"])
            for case in group:
                if case.case_id.endswith("-none"):
                    self.assertEqual(case.features.keyword_hits, ())
                else:
                    self.assertEqual(len(case.features.keyword_hits), 1)
                    self.assertEqual(case.features.keyword_hits[0].keyword, baseline["keyword"])


class AblationTests(unittest.TestCase):
    def test_feature_transforms_are_pure(self) -> None:
        case = parse_case(
            raw_case(
                keyword_hits=[
                    hit("救命", "user_request", True),
                    hit("怎么办", "quote", False),
                ]
            )
        )
        original_hits = case.features.keyword_hits
        dropped = drop_keyword_hits(case.features)
        self.assertEqual(dropped.keyword_hits, ())
        self.assertEqual(case.features.keyword_hits, original_hits)
        blurred = blur_keyword_context(case.features)
        self.assertEqual(len(blurred.keyword_hits), 2)
        self.assertTrue(all(h.context == "unknown" for h in blurred.keyword_hits))
        self.assertTrue(all(h.directed_at_assistant is False for h in blurred.keyword_hits))
        self.assertEqual([h.keyword for h in blurred.keyword_hits], ["救命", "怎么办"])
        self.assertEqual(case.features.keyword_hits, original_hits)
        replaced = case_with_features(case, dropped)
        self.assertEqual(replaced.case_id, case.case_id)
        self.assertEqual(replaced.features.keyword_hits, ())
        self.assertEqual(case.features.keyword_hits, original_hits)

    def test_ablation_rows_cover_all_sources_and_attribution(self) -> None:
        ablation = run_ablation(RuleBaselineClassifier())
        self.assertTrue(ablation["ok"])
        rows = ablation["rows"]
        summary = ablation["summary"]
        self.assertGreater(len(rows), 0)
        self.assertEqual(summary["total_with_keywords"], len(rows))
        self.assertEqual(set(summary["by_source"]), {"dev", "holdout", "controls", "challenge"})
        self.assertEqual(
            sum(
                summary["by_source"][source]["total_with_keywords"]
                for source in summary["by_source"]
            ),
            len(rows),
        )
        self.assertEqual(sum(summary["attribution_counts"].values()), len(rows))
        for row in rows:
            self.assertEqual(row["keyword_dependent"], row["full"] != row["no_keyword"])
            self.assertEqual(row["context_dependent"], row["full"] != row["blind_context"])
            if not row["keyword_dependent"] and not row["context_dependent"]:
                self.assertEqual(row["attribution"], "other_features")
            elif row["keyword_dependent"] and not row["context_dependent"]:
                self.assertEqual(row["attribution"], "keyword_presence_only")
            elif not row["keyword_dependent"] and row["context_dependent"]:
                self.assertEqual(row["attribution"], "context_only")
            else:
                self.assertEqual(row["attribution"], "keyword_and_context")
        help_rows = [row for row in rows if row["full"] == HELP_NOW]
        self.assertEqual(summary["help_now_in_full"], len(help_rows))
        self.assertEqual(
            summary["help_now_remains_without_keyword"],
            sum(1 for row in help_rows if row["no_keyword"] == HELP_NOW),
        )
        self.assertEqual(
            summary["help_now_remains_with_blind_context"],
            sum(1 for row in help_rows if row["blind_context"] == HELP_NOW),
        )


# ---------------------------------------------------------------------------
# 12. 数据集审计、挑战集冻结与探针汇总
# ---------------------------------------------------------------------------


class DatasetAuditAndChallengeTests(unittest.TestCase):
    def _audit(
        self,
        dev: list[Case],
        holdout: list[Case],
        expected: dict[str, dict[str, str]],
        challenge: list[Case] | None = None,
        challenge_labels: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return evaluate.audit_datasets(
            dev,
            holdout,
            expected,
            challenge or [],
            challenge_labels or {},
        )

    def test_real_datasets_audit(self) -> None:
        expected = evaluate.load_expected_labels()
        dev = evaluate.load_dataset(SAMPLES_DIR / "dev_set.json")
        holdout = evaluate.load_dataset(SAMPLES_DIR / "holdout_set.json")
        challenge = evaluate.load_dataset(evaluate.CHALLENGE_SET_PATH)
        challenge_labels = evaluate.load_flat_labels(evaluate.CHALLENGE_LABELS_PATH)
        audit = self._audit(dev, holdout, expected, challenge, challenge_labels)
        self.assertTrue(audit["main"]["ok"])
        self.assertEqual(audit["main"]["exact_duplicate_groups"], [])
        self.assertEqual(audit["main"]["label_conflicts"], [])
        # 同标签的近似特征组（原 84 条保留，属于实验重复）只作冗余提示，不构成标签冲突。
        self.assertTrue(audit["main"]["near_duplicate_groups"])
        self.assertTrue(
            all(len(group["labels"]) == 1 for group in audit["main"]["near_duplicate_groups"])
        )
        self.assertTrue(audit["ok"])

        challenge_groups = {
            tuple(group["case_ids"]): group["labels"]
            for group in audit["challenge"]["exact_duplicate_groups"]
        }
        self.assertIn(("ch-neg-01", "ch-neg-04"), challenge_groups)
        self.assertEqual(challenge_groups[("ch-neg-01", "ch-neg-04")], ["continue_chat"])
        # 冻结挑战集自身存在同特征异标签冲突（ch-ind-02 vs ch-rec-04），必须如实报告。
        self.assertIn(("ch-ind-02", "ch-rec-04"), challenge_groups)
        self.assertEqual(
            challenge_groups[("ch-ind-02", "ch-rec-04")], ["continue_chat", "defer_review"]
        )
        self.assertTrue(audit["challenge"]["label_conflicts"])
        self.assertFalse(audit["challenge"]["ok"])
        self.assertTrue(audit["frozen_challenge_findings"]["exists"])
        self.assertTrue(audit["cross"]["label_conflicts"])

    def test_audit_detects_exact_duplicates_across_splits(self) -> None:
        dev = [parse_case(raw_case("d-1", casual_chat_signals=1))]
        holdout = [parse_case(raw_case("h-1", casual_chat_signals=1))]
        expected = {"dev": {"d-1": CONTINUE_CHAT}, "holdout": {"h-1": CONTINUE_CHAT}}
        audit = self._audit(dev, holdout, expected)
        self.assertFalse(audit["ok"])
        self.assertEqual(len(audit["main"]["exact_duplicate_groups"]), 1)
        self.assertEqual(audit["main"]["exact_duplicate_groups"][0]["case_ids"], ["d-1", "h-1"])

    def test_audit_detects_near_duplicates_with_only_keyword_text_different(self) -> None:
        dev = [
            parse_case(
                raw_case(
                    "d-1",
                    casual_chat_signals=1,
                    keyword_hits=[hit("救命", "quote", False)],
                )
            )
        ]
        holdout = [
            parse_case(
                raw_case(
                    "h-1",
                    casual_chat_signals=1,
                    keyword_hits=[hit("救救我", "quote", False)],
                )
            )
        ]
        expected = {"dev": {"d-1": CONTINUE_CHAT}, "holdout": {"h-1": CONTINUE_CHAT}}
        audit = self._audit(dev, holdout, expected)
        # 同标签的近似特征只作为冗余提示披露，不判为标签泄露。
        self.assertTrue(audit["ok"])
        self.assertEqual(audit["main"]["exact_duplicate_groups"], [])
        self.assertEqual(len(audit["main"]["near_duplicate_groups"]), 1)
        self.assertEqual(audit["main"]["near_duplicate_groups"][0]["case_ids"], ["d-1", "h-1"])
        self.assertEqual(
            audit["main"]["near_duplicate_same_label_groups"][0]["case_ids"], ["d-1", "h-1"]
        )

    def test_audit_detects_label_conflict_for_identical_features(self) -> None:
        dev = [parse_case(raw_case("d-1", casual_chat_signals=1))]
        holdout = [parse_case(raw_case("h-1", casual_chat_signals=1))]
        expected = {"dev": {"d-1": CONTINUE_CHAT}, "holdout": {"h-1": HELP_NOW}}
        audit = self._audit(dev, holdout, expected)
        self.assertFalse(audit["ok"])
        self.assertGreaterEqual(len(audit["main"]["label_conflicts"]), 1)
        labels = audit["main"]["label_conflicts"][0]["labels"]
        self.assertEqual(labels, [CONTINUE_CHAT, HELP_NOW])

    def test_challenge_manifest_frozen_hash_and_distribution(self) -> None:
        report = check_challenge()
        self.assertTrue(report["ok"])
        self.assertEqual(report["problems"], [])
        self.assertGreaterEqual(report["n"], 30)
        self.assertEqual(report["n"], 32)
        self.assertEqual(len(report["topics"]), 8)
        self.assertTrue(all(count == 4 for count in report["topics"].values()))
        declared = report["manifest"]["files"]
        for filename, digest in report["hashes"].items():
            self.assertEqual(declared[filename]["sha256"], digest)

    def test_challenge_metrics_are_reported_but_not_forced_to_perfect(self) -> None:
        cases = evaluate.load_dataset(evaluate.CHALLENGE_SET_PATH)
        labels = evaluate.load_flat_labels(evaluate.CHALLENGE_LABELS_PATH)
        result = evaluate.evaluate_classifier(RuleBaselineClassifier(), cases, labels)
        self.assertEqual(result["n"], 32)
        self.assertEqual(result["metrics"]["total"], 32)
        self.assertLess(result["metrics"]["accuracy"], 1.0)

    def test_evaluate_probes_resolution_consistent(self) -> None:
        probes = evaluate.evaluate_probes(RuleBaselineClassifier())
        self.assertEqual(len(probes), 7)
        self.assertTrue(all(probe["resolution_consistent"] for probe in probes))
        self.assertEqual(sum(1 for probe in probes if probe["fix01_resolution"] == "fixed"), 3)
        self.assertEqual(sum(1 for probe in probes if probe["fix01_resolution"] == "remaining"), 4)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
