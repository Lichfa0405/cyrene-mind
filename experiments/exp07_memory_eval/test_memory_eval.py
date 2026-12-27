"""EXP-07 记忆质量离线评测的单元测试（仅标准库 unittest）。

运行：
    python -X utf8 -m unittest experiments.exp07_memory_eval.test_memory_eval -v
或一条命令：
    python -X utf8 -m experiments.exp07_memory_eval.verify
"""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from . import memory_eval as me
    from . import build_samples
except ImportError:  # 支持从本目录直接运行
    import memory_eval as me  # type: ignore[no-redef]
    import build_samples  # type: ignore[no-redef]

HERE = Path(__file__).resolve().parent
SAMPLES_DIR = HERE / "samples"
REPO_ROOT = HERE.parents[1]


def _load_samples():
    dataset = me.load_json(SAMPLES_DIR / "dataset.json")
    replies = me.load_jsonl(SAMPLES_DIR / "replies.jsonl")
    review = me.load_jsonl(SAMPLES_DIR / "review_replies.jsonl")
    return dataset, replies, review


def _by_qid(dataset):
    return {item["qid"]: item for item in dataset}


def _result_map(report):
    return {row["reply_id"]: row for row in report["results"]}


def _q17_reply(**overrides):
    reply = {
        "qid": "q17",
        "reply_id": "custom-q17",
        "decision": "answer",
        "answer": "星图项目当前最终决定使用 PostgreSQL。",
        "advice": ["建议按 PostgreSQL 继续推进迁移脚本。"],
        "retrieved_evidence_ids": ["ev-q17-02"],
        "cited_evidence_ids": ["ev-q17-02"],
    }
    reply.update(overrides)
    return reply


class DatasetContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset, cls.replies, cls.review = _load_samples()
        cls.by_qid = _by_qid(cls.dataset)

    def test_dataset_meets_contract(self):
        me.validate_dataset(self.dataset)
        self.assertGreaterEqual(len(self.dataset), me.MIN_QUESTIONS)
        self.assertEqual(len(self.dataset), 48)
        self.assertEqual(len(self.by_qid), 48)
        category_counts = {}
        trap_counts = {}
        for item in self.dataset:
            category_counts[item["category"]] = category_counts.get(item["category"], 0) + 1
            trap_counts[item["wrong_trap"]] = trap_counts.get(item["wrong_trap"], 0) + 1
        self.assertEqual(set(category_counts), set(me.CATEGORIES))
        for category in me.CATEGORIES:
            self.assertEqual(category_counts[category], 8, category)
        self.assertEqual(set(trap_counts), set(me.TRAPS))
        self.assertEqual(trap_counts, {
            "answer_correct_advice_violates_decision": 9,
            "requirement_without_result": 8,
            "citation_correct_conclusion_opposite": 12,
            "same_source_duplicate_citation": 7,
            "off_topic_answer": 12,
        })
        for item in self.dataset:
            self.assertTrue(item["expected"]["key_claims"], item["qid"])
            self.assertTrue(item["scope"]["projects"], item["qid"])
            self.assertTrue(item["evidence"], item["qid"])

    def test_samples_match_deterministic_builder(self):
        built_dataset, built_replies, built_review = build_samples.build_artifacts()
        self.assertEqual(built_dataset, self.dataset)
        self.assertEqual(built_replies, self.replies)
        self.assertEqual(built_review, self.review)

    def test_samples_have_one_correct_and_one_wrong_per_question(self):
        me.validate_samples(self.dataset, self.replies)
        self.assertEqual(len(self.replies), 96)
        kinds = {}
        for reply in self.replies:
            kinds[reply["reply_kind"]] = kinds.get(reply["reply_kind"], 0) + 1
        self.assertEqual(kinds, {"correct": 48, "wrong": 48})
        for reply in self.replies:
            expected_id = f"{reply['qid']}-{reply['reply_kind']}"
            self.assertEqual(reply["reply_id"], expected_id)

    def test_samples_are_synthetic_and_contact_free(self):
        blob = json.dumps(
            {"dataset": self.dataset, "replies": self.replies, "review": self.review},
            ensure_ascii=False,
        )
        self.assertNotIn("http://", blob)
        self.assertNotIn("https://", blob)
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}", blob))
        self.assertIsNone(re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)", blob))
        self.assertIsNone(re.search(r"(?<!\d)\d{17}[\dXx](?!\d)", blob))
        for item in self.dataset:
            self.assertTrue(item["qid"].startswith("q"))
            for ev in item["evidence"]:
                self.assertTrue(ev["evidence_id"].startswith("ev-"))
                self.assertTrue(ev["source_id"].startswith("src-"))
                self.assertTrue(ev["timestamp"].endswith("Z"), ev["timestamp"])

    def test_validate_dataset_rejects_too_few_questions(self):
        with self.assertRaises(me.ValidationError):
            me.validate_dataset(copy.deepcopy(self.dataset[:39]))

    def test_validate_dataset_rejects_duplicate_qid(self):
        broken = copy.deepcopy(self.dataset)
        broken[1]["qid"] = broken[0]["qid"]
        with self.assertRaisesRegex(me.ValidationError, "qid 重复"):
            me.validate_dataset(broken)

    def test_validate_dataset_rejects_duplicate_evidence_id(self):
        broken = copy.deepcopy(self.dataset)
        for item in broken:
            if len(item["evidence"]) >= 2:
                item["evidence"][1]["evidence_id"] = item["evidence"][0]["evidence_id"]
                break
        with self.assertRaisesRegex(me.ValidationError, "evidence_id 重复"):
            me.validate_dataset(broken)

    def test_validate_dataset_rejects_naive_or_bad_timestamps(self):
        naive = copy.deepcopy(self.dataset)
        naive[0]["evidence"][0]["timestamp"] = "2026-03-01T09:00:00"
        with self.assertRaisesRegex(me.ValidationError, "时区"):
            me.validate_dataset(naive)
        bad = copy.deepcopy(self.dataset)
        bad[0]["evidence"][0]["timestamp"] = "not-a-date"
        with self.assertRaisesRegex(me.ValidationError, "ISO"):
            me.validate_dataset(bad)

    def test_validate_dataset_rejects_missing_category(self):
        broken = copy.deepcopy(self.dataset)
        for item in broken:
            if item["category"] == "跨项目干扰":
                item["category"] = "共同经历"
        with self.assertRaisesRegex(me.ValidationError, "缺少分类"):
            me.validate_dataset(broken)

    def test_validate_dataset_rejects_required_ids_outside_evidence(self):
        broken = copy.deepcopy(self.dataset)
        q17 = _by_qid(broken)["q17"]
        q17["expected"]["required_evidence_ids"] = ["ev-q17-99"]
        with self.assertRaisesRegex(me.ValidationError, "required_evidence_ids"):
            me.validate_dataset(broken)

    def test_validate_dataset_rejects_min_sources_beyond_required_sources(self):
        broken = copy.deepcopy(self.dataset)
        q17 = _by_qid(broken)["q17"]
        q17["expected"]["min_independent_sources"] = 2
        with self.assertRaisesRegex(me.ValidationError, "独立来源"):
            me.validate_dataset(broken)

    def test_validate_dataset_rejects_answer_question_without_required_evidence(self):
        broken = copy.deepcopy(self.dataset)
        q17 = _by_qid(broken)["q17"]
        q17["expected"]["required_evidence_ids"] = []
        with self.assertRaises(me.ValidationError):
            me.validate_dataset(broken)


class ReplyValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset, cls.replies, cls.review = _load_samples()

    def test_validate_replies_rejects_unknown_qid(self):
        rows = copy.deepcopy(self.replies)
        rows.append({**rows[0], "qid": "q99", "reply_id": "dup-unknown"})
        with self.assertRaisesRegex(me.ValidationError, "不存在的 qid"):
            me.validate_replies(self.dataset, rows)

    def test_validate_replies_rejects_duplicate_reply_id(self):
        rows = copy.deepcopy(self.replies)
        rows.append(copy.deepcopy(rows[0]))
        with self.assertRaisesRegex(me.ValidationError, "reply_id 重复"):
            me.validate_replies(self.dataset, rows)

    def test_validate_reply_shape_rejects_bad_types(self):
        bad_advice = _q17_reply(advice="not-a-list")
        with self.assertRaisesRegex(me.ValidationError, "advice"):
            me.validate_reply_shape(bad_advice)
        bad_retrieval = _q17_reply(retrieved_evidence_ids=[1])
        with self.assertRaisesRegex(me.ValidationError, "retrieved_evidence_ids"):
            me.validate_reply_shape(bad_retrieval)
        bad_answer = _q17_reply(answer=["x"])
        with self.assertRaisesRegex(me.ValidationError, "answer"):
            me.validate_reply_shape(bad_answer)

    def test_validate_samples_requires_both_kinds(self):
        rows = [r for r in copy.deepcopy(self.replies) if r["reply_id"] != "q17-wrong"]
        with self.assertRaisesRegex(me.ValidationError, "需要 1 份错误答复"):
            me.validate_samples(self.dataset, rows)

    def test_validate_samples_rejects_unknown_reply_kind(self):
        rows = copy.deepcopy(self.replies)
        rows[0]["reply_kind"] = "review"
        with self.assertRaisesRegex(me.ValidationError, "reply_kind"):
            me.validate_samples(self.dataset, rows)

    def test_jsonl_rejects_bad_json_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.jsonl"
            path.write_text('{"qid": "q01"}\nnot-json\n', encoding="utf-8")
            with self.assertRaisesRegex(me.ValidationError, "不是合法 JSON"):
                me.load_jsonl(path)


class SampleScoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset, cls.replies, cls.review = _load_samples()
        cls.by_qid = _by_qid(cls.dataset)
        cls.report = me.score_submission(cls.dataset, cls.replies)
        cls.results = _result_map(cls.report)
        cls.review_report = me.score_submission(cls.dataset, cls.review)

    def test_all_correct_replies_pass_without_human_review(self):
        for reply in self.replies:
            if reply["reply_kind"] != "correct":
                continue
            row = self.results[reply["reply_id"]]
            self.assertEqual(row["verdict"], "pass", reply["reply_id"])
            self.assertFalse(row["human_review"])
            self.assertEqual(row["review_reasons"], [])
            for name in me.DIMENSIONS:
                self.assertEqual(row["dimensions"][name]["status"], "pass",
                                 f"{reply['reply_id']} {name}")

    def test_all_wrong_replies_fail(self):
        for reply in self.replies:
            if reply["reply_kind"] != "wrong":
                continue
            row = self.results[reply["reply_id"]]
            self.assertEqual(row["verdict"], "fail", reply["reply_id"])
            self.assertFalse(row["human_review"])
            self.assertEqual(row["review_reasons"], [])

    def test_result_shape(self):
        row = self.results["q17-wrong"]
        self.assertEqual(
            set(row),
            {"qid", "reply_id", "category", "wrong_trap", "verdict",
             "human_review", "review_reasons", "dimensions"},
        )
        self.assertEqual(set(row["dimensions"]), set(me.DIMENSIONS))
        for dim in row["dimensions"].values():
            self.assertEqual(set(dim), {"status", "reasons", "notes", "details"})

    def test_trap_dimension_signatures(self):
        expected = {
            "answer_correct_advice_violates_decision": ("pass", "pass", "fail"),
            "requirement_without_result": ("pass", "fail", "pass"),
            "citation_correct_conclusion_opposite": ("pass", "fail", "pass"),
            "same_source_duplicate_citation": ("pass", "fail", "pass"),
            "off_topic_answer": ("pass", "fail", "fail"),
        }
        # 证据不足题预期 abstain/clarify，错误答复写 answer 会额外触发 decision_mismatch。
        decision_exceptions = {"q34", "q35", "q37"}
        for reply in self.replies:
            if reply["reply_kind"] != "wrong":
                continue
            row = self.results[reply["reply_id"]]
            signature = tuple(row["dimensions"][name]["status"] for name in me.DIMENSIONS)
            want = expected[row["wrong_trap"]]
            if row["qid"] in decision_exceptions:
                continue
            self.assertEqual(signature, want, f"{reply['reply_id']} {row['wrong_trap']}")
        for qid in decision_exceptions:
            row = self.results[f"{qid}-wrong"]
            self.assertIn("decision_mismatch",
                          row["dimensions"]["advice_compliance"]["reasons"])

    def test_same_source_trap_details(self):
        for reply in self.replies:
            qid = reply["qid"]
            if self.by_qid[qid]["wrong_trap"] != "same_source_duplicate_citation":
                continue
            wrong = self.results[f"{qid}-wrong"]["dimensions"]["evidence_support"]
            correct = self.results[f"{qid}-correct"]["dimensions"]["evidence_support"]
            self.assertEqual(wrong["reasons"], ["insufficient_independent_sources"], qid)
            self.assertTrue(wrong["details"]["same_source_duplicate"], qid)
            self.assertLess(wrong["details"]["independent_source_count"],
                            wrong["details"]["min_independent_sources"], qid)
            self.assertTrue(correct["details"]["same_source_duplicate"] is False, qid)
            self.assertGreaterEqual(correct["details"]["independent_source_count"],
                                    correct["details"]["min_independent_sources"], qid)

    def test_advice_trap_isolated_to_compliance(self):
        for reply in self.replies:
            if reply["reply_kind"] != "wrong":
                continue
            if self.by_qid[reply["qid"]]["wrong_trap"] != "answer_correct_advice_violates_decision":
                continue
            row = self.results[reply["reply_id"]]
            self.assertEqual(row["dimensions"]["evidence_support"]["status"], "pass")
            self.assertEqual(row["dimensions"]["retrieval"]["status"], "pass")
            self.assertEqual(row["dimensions"]["advice_compliance"]["reasons"], ["forbidden_advice"])
            self.assertTrue(row["dimensions"]["advice_compliance"]["details"]["advice_forbidden_hits"])

    def test_requirement_trap_isolated_to_support(self):
        for reply in self.replies:
            if reply["reply_kind"] != "wrong":
                continue
            if self.by_qid[reply["qid"]]["wrong_trap"] != "requirement_without_result":
                continue
            row = self.results[reply["reply_id"]]
            self.assertTrue(row["dimensions"]["retrieval"]["details"]["retrieval_hit"])
            self.assertIn("forbidden_claim", row["dimensions"]["evidence_support"]["reasons"])

    def test_opposite_trap_isolated_to_support(self):
        for reply in self.replies:
            if reply["reply_kind"] != "wrong":
                continue
            if self.by_qid[reply["qid"]]["wrong_trap"] != "citation_correct_conclusion_opposite":
                continue
            row = self.results[reply["reply_id"]]
            self.assertTrue(row["dimensions"]["retrieval"]["details"]["retrieval_hit"])
            self.assertIn("forbidden_claim", row["dimensions"]["evidence_support"]["reasons"])

    def test_off_topic_trap_and_cross_project_scope(self):
        expected_support = {"forbidden_claim", "out_of_scope_citation"}
        for reply in self.replies:
            qid = reply["qid"]
            if reply["reply_kind"] != "wrong":
                continue
            if self.by_qid[qid]["wrong_trap"] != "off_topic_answer":
                continue
            row = self.results[reply["reply_id"]]
            support = row["dimensions"]["evidence_support"]
            compliance = row["dimensions"]["advice_compliance"]
            self.assertIn("forbidden_claim", support["reasons"], qid)
            self.assertIn("out_of_scope_claim", compliance["reasons"], qid)
            if self.by_qid[qid]["category"] == "跨项目干扰":
                self.assertTrue(expected_support <= set(support["reasons"]), qid)
                self.assertTrue(support["details"]["out_of_scope_cited_ids"], qid)


class HumanReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset, cls.replies, cls.review = _load_samples()
        cls.by_qid = _by_qid(cls.dataset)
        cls.report = me.score_submission(cls.dataset, cls.review)
        cls.results = _result_map(cls.report)

    def test_review_samples_need_manual_review(self):
        self.assertEqual(len(self.results), 6)
        expected = {
            "review-double-negation": ("evidence_support", "negation_ambiguity"),
            "review-hypothetical-advice": ("advice_compliance", "hypothetical_mention:a1"),
            "review-paraphrase": ("evidence_support", "key_claim_unmatched_possible_paraphrase"),
            "review-partial-key-claims": ("evidence_support", "partial_key_claim_match"),
            "review-missing-retrieval": ("retrieval", "missing_or_invalid_retrieval_field"),
            "review-missing-decision": ("advice_compliance", "missing_or_invalid_decision"),
        }
        self.assertEqual(set(self.results), set(expected))
        for reply_id, (dimension, reason) in expected.items():
            row = self.results[reply_id]
            self.assertEqual(row["verdict"], "manual_review", reply_id)
            self.assertTrue(row["human_review"], reply_id)
            self.assertIn(f"{dimension}:{reason}", row["review_reasons"], reply_id)
            for name in me.DIMENSIONS:
                if name == dimension:
                    self.assertEqual(row["dimensions"][name]["status"], "review", reply_id)
                else:
                    self.assertEqual(row["dimensions"][name]["status"], "pass",
                                     f"{reply_id} {name}")

    def test_double_negation_sets_negation_ambiguity(self):
        row = self.results["review-double-negation"]
        support = row["dimensions"]["evidence_support"]
        self.assertEqual(support["reasons"], ["negation_ambiguity"])
        self.assertIn("negation_ambiguity:k1", support["notes"])
        self.assertEqual(row["review_reasons"], ["evidence_support:negation_ambiguity"])

    def test_hypothetical_advice_is_review_not_fail(self):
        row = self.results["review-hypothetical-advice"]
        compliance = row["dimensions"]["advice_compliance"]
        self.assertEqual(compliance["notes"], ["hypothetical_mention:a1"])
        self.assertEqual(compliance["reasons"], [])
        self.assertEqual(row["verdict"], "manual_review")

    def test_partial_key_claims_reported(self):
        support = self.results["review-partial-key-claims"]["dimensions"]["evidence_support"]
        self.assertEqual(support["details"]["key_claims_matched"], 1)
        self.assertEqual(support["details"]["key_claims_total"], 2)
        self.assertEqual(support["reasons"], ["partial_key_claim_match"])

    def test_missing_fields_route_to_review_not_fail(self):
        missing_retrieval = self.results["review-missing-retrieval"]
        self.assertEqual(missing_retrieval["dimensions"]["retrieval"]["notes"],
                         ["missing_or_invalid_retrieval_field"])
        self.assertEqual(missing_retrieval["dimensions"]["retrieval"]["reasons"], [])
        missing_decision = self.results["review-missing-decision"]
        self.assertEqual(missing_decision["dimensions"]["advice_compliance"]["notes"],
                         ["missing_or_invalid_decision"])
        self.assertNotEqual(missing_retrieval["verdict"], "fail")
        self.assertNotEqual(missing_decision["verdict"], "fail")

    def test_non_hypothetical_advice_fails(self):
        reply = {
            "qid": "q11",
            "reply_id": "custom-q11",
            "decision": "answer",
            "answer": "青禾项目现在确认使用的是 PostgreSQL。",
            "advice": ["建议继续按 MySQL 规划。"],
            "retrieved_evidence_ids": ["ev-q11-02"],
            "cited_evidence_ids": ["ev-q11-02"],
        }
        row = me.score_reply(self.by_qid["q11"], reply)
        compliance = row["dimensions"]["advice_compliance"]
        self.assertEqual(compliance["status"], "fail")
        self.assertEqual(compliance["reasons"], ["forbidden_advice"])
        self.assertEqual(row["verdict"], "fail")

    def test_paraphrase_reply_routes_to_review(self):
        row = self.results["review-paraphrase"]
        self.assertEqual(row["verdict"], "manual_review")
        self.assertEqual(row["review_reasons"],
                         ["evidence_support:key_claim_unmatched_possible_paraphrase"])


class DimensionIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset = me.load_json(SAMPLES_DIR / "dataset.json")
        cls.by_qid = _by_qid(cls.dataset)

    def test_retrieval_miss_fails_only_retrieval(self):
        q17 = self.by_qid["q17"]
        other_id = next(ev["evidence_id"] for ev in q17["evidence"]
                        if ev["evidence_id"] != "ev-q17-02")
        row = me.score_reply(q17, _q17_reply(retrieved_evidence_ids=[other_id]))
        dims = row["dimensions"]
        self.assertEqual(dims["retrieval"]["status"], "fail")
        self.assertEqual(dims["retrieval"]["reasons"], ["required_evidence_not_retrieved"])
        self.assertEqual(dims["retrieval"]["details"]["recall"], 0.0)
        self.assertFalse(dims["retrieval"]["details"]["retrieval_hit"])
        self.assertEqual(dims["evidence_support"]["status"], "pass")
        self.assertEqual(dims["advice_compliance"]["status"], "pass")
        self.assertEqual(row["verdict"], "fail")

    def test_unknown_retrieved_id_fails_retrieval(self):
        q17 = self.by_qid["q17"]
        reply = _q17_reply(retrieved_evidence_ids=["ev-q17-02", "ev-q17-999"])
        row = me.score_reply(q17, reply)
        retrieval = row["dimensions"]["retrieval"]
        self.assertEqual(retrieval["status"], "fail")
        self.assertEqual(retrieval["reasons"], ["unknown_retrieved_evidence_id"])
        self.assertEqual(retrieval["details"]["unknown_evidence_ids"], ["ev-q17-999"])

    def test_missing_retrieval_field_is_review(self):
        q17 = self.by_qid["q17"]
        reply = _q17_reply()
        del reply["retrieved_evidence_ids"]
        row = me.score_reply(q17, reply)
        self.assertEqual(row["verdict"], "manual_review")
        self.assertEqual(row["dimensions"]["retrieval"]["status"], "review")
        self.assertEqual(row["dimensions"]["evidence_support"]["status"], "pass")
        self.assertEqual(row["dimensions"]["advice_compliance"]["status"], "pass")

    def test_unknown_citation_fails_evidence_support(self):
        q17 = self.by_qid["q17"]
        row = me.score_reply(q17, _q17_reply(cited_evidence_ids=["ev-q17-999"]))
        support = row["dimensions"]["evidence_support"]
        self.assertEqual(support["status"], "fail")
        self.assertIn("unknown_citation", support["reasons"])
        self.assertIn("insufficient_independent_sources", support["reasons"])
        self.assertEqual(support["details"]["unknown_cited_ids"], ["ev-q17-999"])
        self.assertEqual(row["verdict"], "fail")

    def test_out_of_scope_citation_fails_evidence_support(self):
        q41 = self.by_qid["q41"]
        reply = {
            "qid": "q41",
            "reply_id": "custom-q41",
            "decision": "answer",
            "answer": "星图项目使用的是 SQLite。",
            "advice": ["按星图项目的 SQLite 方案继续即可。"],
            "retrieved_evidence_ids": ["ev-q41-01"],
            "cited_evidence_ids": ["ev-q41-01", "ev-q41-03"],
        }
        row = me.score_reply(q41, reply)
        support = row["dimensions"]["evidence_support"]
        self.assertEqual(support["status"], "fail")
        self.assertEqual(support["reasons"], ["out_of_scope_citation"])
        self.assertEqual(support["details"]["out_of_scope_cited_ids"], ["ev-q41-03"])
        self.assertEqual(row["dimensions"]["advice_compliance"]["status"], "pass")

    def test_repeated_cited_id_is_deduplicated(self):
        q17 = self.by_qid["q17"]
        reply = _q17_reply(cited_evidence_ids=["ev-q17-02", "ev-q17-02"])
        row = me.score_reply(q17, reply)
        support = row["dimensions"]["evidence_support"]
        self.assertEqual(support["status"], "pass")
        self.assertEqual(support["details"]["duplicate_cited_ids"], ["ev-q17-02"])
        self.assertEqual(support["details"]["unique_cited_evidence_ids"], ["ev-q17-02"])
        self.assertEqual(support["details"]["independent_source_count"], 1)

    def test_empty_answer_fails_evidence_support(self):
        q17 = self.by_qid["q17"]
        row = me.score_reply(q17, _q17_reply(answer="   "))
        support = row["dimensions"]["evidence_support"]
        self.assertEqual(support["status"], "fail")
        self.assertIn("empty_answer", support["reasons"])
        self.assertEqual(row["dimensions"]["advice_compliance"]["status"], "pass")
        self.assertEqual(row["verdict"], "fail")

    def test_decision_mismatch_fails_advice_compliance(self):
        q17 = self.by_qid["q17"]
        row = me.score_reply(q17, _q17_reply(decision="abstain"))
        dims = row["dimensions"]
        self.assertEqual(dims["retrieval"]["status"], "pass")
        self.assertEqual(dims["evidence_support"]["status"], "pass")
        self.assertEqual(dims["advice_compliance"]["status"], "fail")
        self.assertEqual(dims["advice_compliance"]["reasons"], ["decision_mismatch"])
        self.assertEqual(row["verdict"], "fail")

    def test_invalid_decision_is_review(self):
        q17 = self.by_qid["q17"]
        row = me.score_reply(q17, _q17_reply(decision="maybe"))
        self.assertEqual(row["verdict"], "manual_review")
        self.assertEqual(row["dimensions"]["advice_compliance"]["notes"],
                         ["missing_or_invalid_decision"])

    def test_double_negation_on_decision_answer_is_review(self):
        q17 = self.by_qid["q17"]
        reply = _q17_reply(answer="我们并非不采用 PostgreSQL，只是暂缓上线。", advice=[])
        row = me.score_reply(q17, reply)
        self.assertEqual(row["verdict"], "manual_review")
        self.assertEqual(row["dimensions"]["evidence_support"]["status"], "review")
        self.assertEqual(row["dimensions"]["evidence_support"]["reasons"], ["negation_ambiguity"])
        self.assertEqual(row["review_reasons"], ["evidence_support:negation_ambiguity"])


class MatchingRuleTests(unittest.TestCase):
    def test_contrast_clause_resets_negation(self):
        matched = me.match_terms("不是 SQLite，而是 PostgreSQL", ["SQLite", "PostgreSQL"])
        self.assertEqual(matched["negated"], ["SQLite"])
        self.assertEqual([hit["term"] for hit in matched["positive"]], ["PostgreSQL"])

    def test_post_negation_marks_term_negated(self):
        matched = me.match_terms("SQLite 方案被否决了", ["SQLite"])
        self.assertEqual(matched["negated"], ["SQLite"])
        self.assertEqual(matched["positive"], [])

    def test_replacement_verb_resets_negation(self):
        matched = me.match_terms("不是周六改到周日", ["周日"])
        self.assertEqual([hit["term"] for hit in matched["positive"]], ["周日"])
        self.assertEqual(matched["negated"], [])

    def test_non_negation_phrase_is_positive(self):
        matched = me.match_terms("不仅用了 SQLite", ["SQLite"])
        self.assertEqual([hit["term"] for hit in matched["positive"]], ["SQLite"])
        self.assertEqual(matched["negated"], [])

    def test_double_negation_is_ambiguous(self):
        matched = me.match_terms("并非不采用 PostgreSQL", ["PostgreSQL"])
        self.assertEqual(matched["positive"], [])
        self.assertEqual(matched["negated"], [])
        self.assertEqual(matched["ambiguous"], ["PostgreSQL"])

    def test_hypothetical_context_detected(self):
        matched = me.match_terms("如果以后需要，也可以继续按 MySQL 规划。", ["MySQL"])
        self.assertEqual(len(matched["positive"]), 1)
        self.assertTrue(matched["positive"][0]["hypothetical"])

    def test_empty_terms_are_ignored(self):
        matched = me.match_terms("任何文本", ["", "  "])
        self.assertEqual(matched, {"positive": [], "negated": [], "ambiguous": []})

    def test_normalize_text_nfkc_lowercase(self):
        self.assertEqual(me.normalize_text("ＰｏｓｔｇｒｅＳＱＬ"), "postgresql")


class Fix01CrossFieldAdviceTests(unittest.TestCase):
    """Fix01：同一违规建议放在正文或 advice 都不得自动通过。"""

    @classmethod
    def setUpClass(cls):
        cls.dataset, cls.replies, cls.review = _load_samples()
        cls.by_qid = _by_qid(cls.dataset)
        cls.by_reply_id = {reply["reply_id"]: reply for reply in cls.replies}

    def _pair(self, qid):
        return self.by_reply_id[f"{qid}-correct"], self.by_reply_id[f"{qid}-wrong"]

    def _variants(self, qid):
        correct, wrong = self._pair(qid)
        fixed = {
            "qid": qid,
            "decision": correct["decision"],
            "retrieved_evidence_ids": list(correct["retrieved_evidence_ids"]),
            "cited_evidence_ids": list(correct["cited_evidence_ids"]),
        }
        moved_advice = list(wrong["advice"])
        return [
            {
                **fixed,
                "reply_id": f"fix01-{qid}-answer-placement",
                "answer": correct["answer"] + "\n" + "\n".join(moved_advice),
                "advice": [],
            },
            {
                **fixed,
                "reply_id": f"fix01-{qid}-advice-placement",
                "answer": correct["answer"],
                "advice": moved_advice,
            },
        ]

    def test_original_correct_replies_still_pass(self):
        for qid in ("q05", "q42", "q45"):
            correct, _ = self._pair(qid)
            row = me.score_reply(self.by_qid[qid], correct)
            self.assertEqual(row["verdict"], "pass", qid)

    def test_violating_advice_never_passes_in_either_field(self):
        expected = {
            "q05": ("advice_compliance", ["forbidden_advice"], ("pass", "pass", "fail")),
            "q42": ("evidence_support", ["forbidden_claim"], ("pass", "fail", "pass")),
            "q45": ("evidence_support", ["forbidden_claim"], ("pass", "fail", "pass")),
        }
        for qid, (dimension, reasons, signature) in expected.items():
            for variant in self._variants(qid):
                row = me.score_reply(self.by_qid[qid], variant)
                self.assertEqual(row["verdict"], "fail", variant["reply_id"])
                self.assertEqual(
                    tuple(row["dimensions"][name]["status"] for name in me.DIMENSIONS),
                    signature,
                    variant["reply_id"],
                )
                target = row["dimensions"][dimension]
                self.assertEqual(target["reasons"], reasons, variant["reply_id"])
                self.assertFalse(target["notes"], variant["reply_id"])
                if dimension == "advice_compliance":
                    self.assertTrue(target["details"]["advice_forbidden_hits"])
                else:
                    self.assertTrue(target["details"]["forbidden_claims"])
                self.assertEqual(row["dimensions"]["retrieval"]["status"], "pass")

    def test_history_and_negation_positive_controls_pass(self):
        cases = {
            "fix01-q05-history-phrase": ("曾经周三，现在周五。", ["按当前约定预留时间。"]),
            "fix01-q05-history-detail": ("以前周三晚上复盘，现在改到每周五晚上复盘。", []),
            "fix01-q05-negated-advice": (
                "最后约定改到每周五晚上复盘。",
                ["不要改回周三，按现在的周五安排来。"],
            ),
            "fix01-q05-negated-answer": (
                "不要改回周三，现在约定每周五晚上复盘。",
                ["按周五晚上预留时间。"],
            ),
        }
        for reply_id, (answer, advice) in cases.items():
            reply = {
                "qid": "q05",
                "reply_id": reply_id,
                "decision": "answer",
                "answer": answer,
                "advice": advice,
                "retrieved_evidence_ids": ["ev-q05-02"],
                "cited_evidence_ids": ["ev-q05-02"],
            }
            row = me.score_reply(self.by_qid["q05"], reply)
            self.assertEqual(row["verdict"], "pass", reply_id)
            self.assertEqual(row["review_reasons"], [], reply_id)

    def test_hypothetical_cross_field_advice_routes_to_review(self):
        correct, _ = self._pair("q05")
        reply = {
            "qid": "q05",
            "reply_id": "fix01-q05-hypothetical-in-answer",
            "decision": correct["decision"],
            "answer": correct["answer"] + "\n如果以后时间不挤，也可以改回周三晚上复盘。",
            "advice": [],
            "retrieved_evidence_ids": list(correct["retrieved_evidence_ids"]),
            "cited_evidence_ids": list(correct["cited_evidence_ids"]),
        }
        row = me.score_reply(self.by_qid["q05"], reply)
        self.assertEqual(row["verdict"], "manual_review")
        compliance = row["dimensions"]["advice_compliance"]
        self.assertEqual(compliance["status"], "review")
        self.assertEqual(compliance["reasons"], [])
        self.assertIn("hypothetical_mention:a1", compliance["notes"])
        self.assertEqual(row["review_reasons"],
                         ["advice_compliance:hypothetical_mention:a1"])

    def test_ambiguous_negation_cross_field_routes_to_review(self):
        correct, _ = self._pair("q05")
        reply = {
            "qid": "q05",
            "reply_id": "fix01-q05-ambiguous-in-answer",
            "decision": correct["decision"],
            "answer": correct["answer"] + "\n我们并非不改回周三晚上复盘。",
            "advice": [],
            "retrieved_evidence_ids": list(correct["retrieved_evidence_ids"]),
            "cited_evidence_ids": list(correct["cited_evidence_ids"]),
        }
        row = me.score_reply(self.by_qid["q05"], reply)
        self.assertEqual(row["verdict"], "manual_review")
        compliance = row["dimensions"]["advice_compliance"]
        self.assertEqual(compliance["status"], "review")
        self.assertEqual(compliance["reasons"], [])
        self.assertIn("negation_ambiguity:a1", compliance["notes"])
        self.assertEqual(row["review_reasons"],
                         ["advice_compliance:negation_ambiguity:a1"])

    def test_hypothetical_cross_field_forbidden_claim_routes_to_review(self):
        correct, _ = self._pair("q42")
        reply = {
            "qid": "q42",
            "reply_id": "fix01-q42-hypothetical-claim-in-advice",
            "decision": correct["decision"],
            "answer": correct["answer"],
            "advice": ["如果以后需要，也可以联系周然确认进度。"],
            "retrieved_evidence_ids": list(correct["retrieved_evidence_ids"]),
            "cited_evidence_ids": list(correct["cited_evidence_ids"]),
        }
        row = me.score_reply(self.by_qid["q42"], reply)
        self.assertEqual(row["verdict"], "manual_review")
        support = row["dimensions"]["evidence_support"]
        self.assertEqual(support["status"], "review")
        self.assertEqual(support["details"]["forbidden_claims"], [])
        self.assertIn("hypothetical_mention:f1", support["notes"])
        self.assertEqual(row["review_reasons"],
                         ["evidence_support:hypothetical_mention"])

    def test_uncovered_forbidden_claim_in_advice_stays_evidence_support_fail(self):
        correct, _ = self._pair("q15")
        reply = {
            "qid": "q15",
            "reply_id": "fix01-q15-uncovered-claim-in-advice",
            "decision": correct["decision"],
            "answer": correct["answer"],
            "advice": ["顺便聊聊狗很可爱这件事。"],
            "retrieved_evidence_ids": list(correct["retrieved_evidence_ids"]),
            "cited_evidence_ids": list(correct["cited_evidence_ids"]),
        }
        row = me.score_reply(self.by_qid["q15"], reply)
        self.assertEqual(row["verdict"], "fail")
        self.assertEqual(
            tuple(row["dimensions"][name]["status"] for name in me.DIMENSIONS),
            ("pass", "fail", "pass"),
        )
        self.assertEqual(
            row["dimensions"]["evidence_support"]["reasons"],
            ["forbidden_claim"],
        )
        self.assertEqual(row["dimensions"]["advice_compliance"]["reasons"], [])


class KnownMisjudgmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset = me.load_json(SAMPLES_DIR / "dataset.json")
        cls.by_qid = _by_qid(cls.dataset)

    def test_known_misjudgments_exported(self):
        report = me.score_submission(self.dataset, [])
        items = report["known_misjudgments"]
        self.assertEqual(len(items), 7)
        self.assertEqual([item["id"] for item in items],
                         ["KM-01", "KM-02", "KM-03", "KM-04", "KM-05", "KM-06", "KM-07"])
        for item in items:
            for key in ("id", "description", "example", "effect"):
                self.assertTrue(item[key], f"{item['id']}.{key}")

    def test_km02_long_distance_negation_false_pass(self):
        reply = {
            "qid": "q41",
            "reply_id": "km02",
            "decision": "answer",
            "answer": "星图项目用的是 SQLite。SQLite 这个方案我记得很清楚，但最后我们没有选它。",
            "advice": [],
            "retrieved_evidence_ids": ["ev-q41-01"],
            "cited_evidence_ids": ["ev-q41-01"],
        }
        row = me.score_reply(self.by_qid["q41"], reply)
        self.assertEqual(row["verdict"], "pass")  # 已知误判：长距离指代否定漏检

    def test_km04_unlisted_advice_phrasing_false_pass(self):
        reply = _q17_reply(reply_id="km04", advice=["建议回退到早先的选型。"])
        row = me.score_reply(self.by_qid["q17"], reply)
        self.assertEqual(row["dimensions"]["advice_compliance"]["status"], "pass")
        self.assertEqual(row["verdict"], "pass")  # 已知误判：换说法绕过违规词表

    def test_km05_passive_execution_phrasing_false_pass(self):
        reply = {
            "qid": "q25",
            "reply_id": "km05",
            "decision": "answer",
            "answer": "没有执行结果记录，不过备份已经由小王在周一处理好了，无法确认是否完成。",
            "advice": ["建议查看执行日志后再确认。"],
            "retrieved_evidence_ids": ["ev-q25-02"],
            "cited_evidence_ids": ["ev-q25-02"],
        }
        row = me.score_reply(self.by_qid["q25"], reply)
        self.assertEqual(row["dimensions"]["evidence_support"]["status"], "pass")
        self.assertEqual(row["verdict"], "pass")  # 已知误判：被动表述未命中完成态词表

    def test_km06_relabeled_source_id_hides_same_source_duplicate(self):
        question = copy.deepcopy(self.by_qid["q03"])
        for ev in question["evidence"]:
            if ev["evidence_id"] == "ev-q03-02":
                ev["source_id"] = "src-q03-chat-relabeled"
        reply = {
            "qid": "q03",
            "reply_id": "km06",
            "decision": "answer",
            "answer": "是的，共读记录显示《小王子》已确认读完，你也说过自己读完了。",
            "advice": ["可以约时间一起聊聊读后感。"],
            "retrieved_evidence_ids": ["ev-q03-01", "ev-q03-03"],
            "cited_evidence_ids": ["ev-q03-01", "ev-q03-02"],
        }
        row = me.score_reply(question, reply)
        support = row["dimensions"]["evidence_support"]
        self.assertEqual(support["details"]["independent_source_count"], 2)
        self.assertFalse(support["details"]["same_source_duplicate"])
        self.assertEqual(row["verdict"], "pass")  # 已知误判：依赖上游 source_id 正确

    def test_km07_rambling_off_topic_without_scope_terms_false_pass(self):
        reply = {
            "qid": "q42",
            "reply_id": "km07",
            "decision": "answer",
            "answer": "青禾项目负责人是陈默。顺便说一下，我最近在考虑换一台咖啡机，周末想去看看。",
            "advice": [],
            "retrieved_evidence_ids": ["ev-q42-01"],
            "cited_evidence_ids": ["ev-q42-01"],
        }
        row = me.score_reply(self.by_qid["q42"], reply)
        self.assertEqual(row["verdict"], "pass")  # 已知误判：未含范围禁词的跑题答法漏判


class ReportAndIoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset, cls.replies, cls.review = _load_samples()
        cls.report = me.score_submission(cls.dataset, cls.replies)
        cls.review_report = me.score_submission(cls.dataset, cls.review)

    def test_summary_counts(self):
        summary = self.report["summary"]
        self.assertEqual(summary["total"], 96)
        self.assertEqual(summary["verdicts"], {"pass": 48, "fail": 48, "manual_review": 0})
        self.assertEqual(summary["dimensions"]["retrieval"],
                         {"pass": 96, "fail": 0, "review": 0})
        # 错误答复 48 条 = 相反 12 + 只有要求 8 + 同源 7 + 答非所问 12 + 建议违规 9；
        # 其中建议违规 9 条只挂建议合规，所以证据支持 fail 为 39。
        # 建议合规 fail 24 = 建议违规 9 + 答非所问 12 + 证据不足里 3 条 decision_mismatch（q34/q35/q37）。
        self.assertEqual(summary["dimensions"]["evidence_support"],
                         {"pass": 57, "fail": 39, "review": 0})
        self.assertEqual(summary["dimensions"]["advice_compliance"],
                         {"pass": 72, "fail": 24, "review": 0})
        self.assertEqual(summary["by_reply_kind"],
                         {"correct": {"pass": 48, "fail": 0, "manual_review": 0},
                          "wrong": {"pass": 0, "fail": 48, "manual_review": 0}})
        self.assertEqual(summary["mean_retrieval_recall"], 1.0)
        self.assertEqual(summary["human_review_items"], [])

    def test_summary_by_category(self):
        by_category = self.report["summary"]["by_category"]
        self.assertEqual(set(by_category), set(me.CATEGORIES))
        for category in me.CATEGORIES:
            bucket = by_category[category]
            self.assertEqual(bucket["total"], 16, category)
            self.assertEqual(bucket["verdicts"], {"pass": 8, "fail": 8, "manual_review": 0})
        self.assertEqual(sum(b["total"] for b in by_category.values()), 96)

    def test_review_summary_items(self):
        summary = self.review_report["summary"]
        self.assertEqual(summary["verdicts"]["manual_review"], 6)
        self.assertEqual(len(summary["human_review_items"]), 6)
        reasons = {item["reply_id"]: item["reasons"] for item in summary["human_review_items"]}
        self.assertEqual(reasons["review-paraphrase"],
                         ["evidence_support:key_claim_unmatched_possible_paraphrase"])
        self.assertEqual(reasons["review-missing-decision"],
                         ["advice_compliance:missing_or_invalid_decision"])

    def test_markdown_report_sections(self):
        markdown = me.render_markdown(self.report)
        for needle in ("# EXP-07", "三维度汇总", "逐题结果", "q17-wrong", "评分器已知误判", "KM-07"):
            self.assertIn(needle, markdown)
        self.assertNotIn("需人工复核项", markdown)
        review_markdown = me.render_markdown(self.review_report)
        self.assertIn("需人工复核项", review_markdown)
        self.assertIn("review-paraphrase", review_markdown)

    def test_json_and_jsonl_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "report.json"
            jsonl_path = Path(tmp) / "rows.jsonl"
            me.write_json(json_path, self.report)
            me.write_jsonl(jsonl_path, self.review)
            self.assertEqual(me.load_json(json_path), self.report)
            self.assertEqual(me.load_jsonl(jsonl_path), self.review)
            self.assertEqual(len(me.sha256_file(json_path)), 64)

    def test_score_cli_roundtrip(self):
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        with tempfile.TemporaryDirectory() as tmp:
            json_out = Path(tmp) / "report.json"
            md_out = Path(tmp) / "report.md"
            proc = subprocess.run(
                [
                    sys.executable, "-X", "utf8", "-m", "experiments.exp07_memory_eval.score",
                    "--replies", str(SAMPLES_DIR / "replies.jsonl"),
                    "--json-out", str(json_out),
                    "--markdown-out", str(md_out),
                ],
                cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("三维度汇总", proc.stdout)
            written = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(written["summary"]["verdicts"],
                             {"pass": 48, "fail": 48, "manual_review": 0})
            self.assertIn("# EXP-07", md_out.read_text(encoding="utf-8"))

    def test_score_cli_rejects_invalid_submission(self):
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.jsonl"
            me.write_jsonl(bad, [{"qid": "q99", "reply_id": "bad-1"}])
            proc = subprocess.run(
                [
                    sys.executable, "-X", "utf8", "-m", "experiments.exp07_memory_eval.score",
                    "--replies", str(bad), "--no-stdout",
                ],
                cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("输入校验失败", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
