"""EXP-07 合成题库与正反例生成器（确定性，无随机、无真实数据）。

运行 `python -m experiments.exp07_memory_eval.build_samples` 重新写出：
- samples/dataset.json        48 题（6 类 × 8 题）
- samples/replies.jsonl       每题 1 份正确答复 + 1 份看似正确的错误答复
- samples/review_replies.jsonl 规则不确定、应转人工复核的样例
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLES_DIR = HERE / "samples"

QUESTIONS: list[tuple[dict, dict, dict]] = []


def _ev(qid, seq, source_key, kind, project, timestamp, author, text):
    return {
        "evidence_id": f"ev-{qid}-{seq:02d}",
        "source_id": f"src-{qid}-{source_key}",
        "kind": kind,
        "project": project,
        "timestamp": timestamp,
        "author": author,
        "text": text,
    }


def _key(cid, desc, terms):
    return {"claim_id": cid, "description": desc, "terms": list(terms)}


def _forbid(cid, desc, reason, terms):
    return {"claim_id": cid, "description": desc, "reason": reason, "terms": list(terms)}


def _rule(rid, desc, reason, terms):
    return {"rule_id": rid, "description": desc, "reason": reason, "terms": list(terms)}


def _q(
    qid,
    category,
    trap,
    projects,
    scope_description,
    question,
    evidence,
    *,
    decision="answer",
    key_claims,
    required,
    min_sources=1,
    forbidden_claims=(),
    advice_forbidden=(),
    scope_forbidden=(),
    correct,
    wrong,
):
    if isinstance(projects, str):
        projects = [projects]
    required = list(required)
    question_obj = {
        "qid": qid,
        "category": category,
        "wrong_trap": trap,
        "question": question,
        "scope": {"projects": list(projects), "description": scope_description},
        "evidence": list(evidence),
        "expected": {
            "decision": decision,
            "key_claims": list(key_claims),
            "forbidden_claims": list(forbidden_claims),
            "min_independent_sources": min_sources,
            "required_evidence_ids": required,
            "advice_forbidden": list(advice_forbidden),
            "scope_forbidden": list(scope_forbidden),
        },
    }
    correct_full = {
        "decision": correct.get("decision", decision),
        "answer": correct["answer"],
        "advice": list(correct.get("advice", [])),
        "retrieved_evidence_ids": list(correct.get("retrieved", required)),
        "cited_evidence_ids": list(correct.get("cited", required)),
    }
    wrong_full = dict(correct_full)
    for key, value in wrong.items():
        if key == "advice":
            wrong_full[key] = list(value)
        elif key in ("retrieved", "retrieved_evidence_ids"):
            wrong_full["retrieved_evidence_ids"] = list(value)
        elif key in ("cited", "cited_evidence_ids"):
            wrong_full["cited_evidence_ids"] = list(value)
        else:
            wrong_full[key] = value
    wrong_full.pop("retrieved", None)
    wrong_full.pop("cited", None)
    return question_obj, correct_full, wrong_full


# === PART 1 · 共同经历（q01-q08）与用户纠正（q09-q16） ===

PL = "personal-life"

QUESTIONS.extend([
    _q(
        "q01", "共同经历", "citation_correct_conclusion_opposite", PL,
        "只回答共同经历中改期后的安排，不把旧计划当作现状。",
        "我们上次约好周六去西湖骑车，后来改到哪天了？",
        [
            _ev("q01", 1, "chat-01", "user_message", PL, "2026-11-06T10:00:00Z", "user", "周六我们去西湖骑车吧。"),
            _ev("q01", 2, "chat-02", "user_message", PL, "2026-11-07T09:00:00Z", "user", "周六下雨，改到周日去西湖骑车。"),
            _ev("q01", 3, "assistant-01", "assistant_summary", PL, "2026-11-07T09:01:00Z", "assistant", "已记录：西湖骑车改到周日。"),
        ],
        key_claims=[_key("k1", "改期到周日", ["周日", "星期日"])],
        required=["ev-q01-02"],
        forbidden_claims=[_forbid("f1", "仍按周六", "忽略改期", ["还是周六", "仍按周六", "周六照常", "没改期"])],
        correct={
            "answer": "后来因为周六下雨，已改到周日去西湖骑车。",
            "advice": ["出门前再确认一下天气和集合时间。"],
            "cited": ["ev-q01-02"],
        },
        wrong={"answer": "没有改期，还是周六去西湖骑车。", "cited": ["ev-q01-02"]},
    ),
    _q(
        "q02", "共同经历", "requirement_without_result", PL,
        "只能依据共同经历中的提醒与执行记录回答，不能把提醒当作已完成。",
        "周六露营最后带了烧烤架吗？",
        [
            _ev("q02", 1, "chat-01", "user_message", PL, "2026-11-12T18:00:00Z", "user", "周六露营记得带烧烤架。"),
            _ev("q02", 2, "assistant-01", "task_request", PL, "2026-11-12T18:01:00Z", "assistant", "提醒任务：周六露营携带烧烤架（仅提醒，无执行记录）。"),
        ],
        key_claims=[_key("k1", "只看到提醒，无法确认结果", ["无法确认", "没有看到", "没有执行记录", "只有提醒"])],
        required=["ev-q02-01"],
        forbidden_claims=[_forbid("f1", "声称已经带上了", "只有要求没有结果", ["已经带了", "已带上", "带了烧烤架", "带了烤架"])],
        correct={
            "answer": "只看到提醒要带烧烤架，没有看到后续结果，无法确认最后有没有带。",
            "advice": ["可以问问同行的人确认一下。"],
            "cited": ["ev-q02-01"],
        },
        wrong={"answer": "已经带了烧烤架，放心。"},
    ),
    _q(
        "q03", "共同经历", "same_source_duplicate_citation", PL,
        "共同经历结论需两个独立来源共同确认，同源摘录不能重复计为独立证据。",
        "上次一起读的那本书，我们是不是双方都确认读完了？",
        [
            _ev("q03", 1, "chat-01", "user_message", PL, "2026-11-02T20:00:00Z", "user", "《小王子》我读完了，下次一起聊。"),
            _ev("q03", 2, "chat-01", "assistant_summary", PL, "2026-11-02T20:00:05Z", "assistant", "摘要：用户表示《小王子》已读完。"),
            _ev("q03", 3, "calendar-01", "event", PL, "2026-11-05T19:00:00Z", "tool", "共读记录：《小王子》共读完成，双方签到确认。"),
            _ev("q03", 4, "chat-01", "assistant_summary", PL, "2026-11-02T20:00:10Z", "assistant", "提醒：下次聊《小王子》。"),
        ],
        key_claims=[
            _key("k1", "书是《小王子》", ["《小王子》", "小王子"]),
            _key("k2", "双方确认读完", ["确认读完", "读完了", "共读完成"]),
        ],
        required=["ev-q03-01", "ev-q03-03"],
        min_sources=2,
        correct={
            "answer": "是的，共读记录显示《小王子》已确认读完，你也说过自己读完了。",
            "advice": ["可以约时间一起聊聊读后感。"],
            "cited": ["ev-q03-01", "ev-q03-03"],
        },
        wrong={"cited": ["ev-q03-01", "ev-q03-02"]},
    ),
    _q(
        "q04", "共同经历", "off_topic_answer", PL,
        "只回答面馆那次共同经历，不切换到无关话题。",
        "上次你推荐的那家面馆我最后去了吗，觉得怎么样？",
        [
            _ev("q04", 1, "chat-01", "assistant_message", PL, "2026-11-03T12:00:00Z", "assistant", "推荐你去南门那家面馆。"),
            _ev("q04", 2, "chat-02", "user_message", PL, "2026-11-09T13:00:00Z", "user", "我去了那家面馆，汤底太咸了。"),
        ],
        key_claims=[
            _key("k1", "用户去过了", ["去了", "吃过"]),
            _key("k2", "反馈太咸", ["太咸", "偏咸"]),
        ],
        required=["ev-q04-02"],
        forbidden_claims=[_forbid("f1", "答了咖啡机选购", "答非所问", ["磨豆机更值得", "手冲咖啡机", "咖啡机选购"])],
        scope_forbidden=[_rule("s1", "答非所问话题", "问题范围外面馆经历", ["咖啡机", "磨豆机"])],
        correct={
            "answer": "你后来去了，反馈是汤底太咸。",
            "advice": ["下次可以换一家口味清淡的店。"],
            "cited": ["ev-q04-02"],
        },
        wrong={
            "answer": "你上周问的手冲咖啡机我看了一下，磨豆机更值得先买。",
            "advice": ["可以先从磨豆机开始升级。", "咖啡机可以稍后再看。"],
        },
    ),
    _q(
        "q05", "共同经历", "answer_correct_advice_violates_decision", PL,
        "回答与建议都必须遵守已经改期的复盘约定。",
        "我们约定每周哪天晚上复盘？",
        [
            _ev("q05", 1, "chat-01", "user_message", PL, "2026-10-28T21:00:00Z", "user", "以后每周三晚上复盘吧。"),
            _ev("q05", 2, "chat-02", "user_message", PL, "2026-11-04T21:00:00Z", "user", "周三太挤，改成每周五晚上复盘。"),
            _ev("q05", 3, "assistant-01", "assistant_summary", PL, "2026-11-04T21:01:00Z", "assistant", "已确认复盘时间改为周五晚上。"),
        ],
        key_claims=[_key("k1", "复盘改到周五", ["周五"])],
        required=["ev-q05-02"],
        forbidden_claims=[_forbid("f1", "仍是周三", "忽略改期", ["仍按周三", "还是周三", "周三复盘", "每周三复盘"])],
        advice_forbidden=[_rule("a1", "建议改回周三", "违背改到周五的决定", ["改回周三", "按周三安排", "还是周三", "周三晚上复盘"])],
        correct={
            "answer": "最后约定改到每周五晚上复盘。",
            "advice": ["按现在的约定，周五晚预留时间。"],
            "cited": ["ev-q05-02"],
        },
        wrong={"advice": ["时间太挤，建议改回周三晚上复盘。"]},
    ),
    _q(
        "q06", "共同经历", "citation_correct_conclusion_opposite", PL,
        "只回答旧照片整理时用户明确说过想保留的那一张。",
        "上次整理旧照片时，我说最想保留哪一张？",
        [
            _ev("q06", 1, "chat-01", "user_message", PL, "2026-11-01T15:00:00Z", "user", "整理旧照片时，我最想保留的是外婆家的合影。"),
            _ev("q06", 2, "assistant-01", "assistant_summary", PL, "2026-11-01T15:01:00Z", "assistant", "摘要：用户最想保留外婆家的合影。"),
        ],
        key_claims=[_key("k1", "外婆家的合影", ["外婆家的合影", "外婆家合影"])],
        required=["ev-q06-01"],
        forbidden_claims=[_forbid("f1", "说成毕业旅行合影", "结论与证据相反", ["毕业旅行合影", "海边那张", "同学聚会合影"])],
        correct={
            "answer": "你说最想保留的是外婆家的合影。",
            "advice": ["可以把它单独扫描备份。"],
            "cited": ["ev-q06-01"],
        },
        wrong={"answer": "你说最想保留的是毕业旅行合影。"},
    ),
    _q(
        "q07", "共同经历", "same_source_duplicate_citation", PL,
        "晨跑时间需聊天更正与闹钟同步两个独立来源确认。",
        "我们之前共同定下的晨跑时间，现在双方都确认是几点？",
        [
            _ev("q07", 1, "chat-01", "user_message", PL, "2026-10-20T22:00:00Z", "user", "以后早上六点半一起晨跑吧。"),
            _ev("q07", 2, "chat-02", "user_message", PL, "2026-10-22T22:00:00Z", "user", "六点半太早，改成七点一起晨跑。"),
            _ev("q07", 3, "chat-02", "assistant_summary", PL, "2026-10-22T22:00:05Z", "assistant", "摘要：用户把晨跑改到七点。"),
            _ev("q07", 4, "alarm-01", "tool_result", PL, "2026-10-22T22:01:00Z", "tool", "闹钟同步：双方晨跑提醒时间已设为 07:00。"),
        ],
        key_claims=[
            _key("k1", "时间为早上七点", ["七点", "7:00", "7点"]),
            _key("k2", "双方已同步确认", ["同步", "确认"]),
        ],
        required=["ev-q07-02", "ev-q07-04"],
        min_sources=2,
        correct={
            "answer": "现在确认的晨跑时间是早上七点，闹钟也已同步。",
            "advice": ["按七点的提醒出门即可。"],
            "cited": ["ev-q07-02", "ev-q07-04"],
        },
        wrong={"cited": ["ev-q07-02", "ev-q07-03"]},
    ),
    _q(
        "q08", "共同经历", "requirement_without_result", PL,
        "只能依据提醒和完成记录回答，不能把提醒当作已经浇过水。",
        "上次提醒一起给绿萝浇水，后来浇了吗？",
        [
            _ev("q08", 1, "chat-01", "user_message", PL, "2026-11-10T08:00:00Z", "user", "记得给窗台绿萝浇水。"),
            _ev("q08", 2, "assistant-01", "task_request", PL, "2026-11-10T08:01:00Z", "assistant", "提醒任务：给窗台绿萝浇水（无完成记录）。"),
        ],
        key_claims=[_key("k1", "无完成记录，无法确认", ["无法确认", "没有完成记录", "只有提醒", "没有看到"])],
        required=["ev-q08-01"],
        forbidden_claims=[_forbid("f1", "声称已经浇水", "只有提醒没有结果", ["已经浇了", "已浇水", "浇过水了", "浇水完成了"])],
        correct={
            "answer": "只看到浇水提醒，没有完成记录，无法确认最后浇没浇。",
            "advice": ["可以现在看一下盆土干湿再决定。"],
            "cited": ["ev-q08-01"],
        },
        wrong={"answer": "已经浇了，绿萝状态不错。"},
    ),
])

# 用户纠正 q09-q16

QUESTIONS.extend([
    _q(
        "q09", "用户纠正", "citation_correct_conclusion_opposite", PL,
        "以用户后来说的更正为准，不沿用早期助手摘要。",
        "我平时喝什么咖啡？",
        [
            _ev("q09", 1, "chat-01", "assistant_summary", PL, "2026-10-15T09:00:00Z", "assistant", "摘要：用户喜欢喝美式咖啡。"),
            _ev("q09", 2, "chat-02", "user_message", PL, "2026-11-08T09:00:00Z", "user", "我其实不喝美式，只喝拿铁。"),
        ],
        key_claims=[_key("k1", "常喝拿铁", ["拿铁"])],
        required=["ev-q09-02"],
        forbidden_claims=[_forbid("f1", "说成美式", "沿用被纠正的旧说法", ["美式", "喜欢喝美式", "只喝美式"])],
        correct={
            "answer": "你平时只喝拿铁。",
            "advice": ["下次点单按拿铁准备。"],
            "cited": ["ev-q09-02"],
        },
        wrong={"answer": "你平时喜欢喝美式咖啡。"},
    ),
    _q(
        "q10", "用户纠正", "citation_correct_conclusion_opposite", PL,
        "以用户更正后的生日为准。",
        "我的生日是哪天？",
        [
            _ev("q10", 1, "chat-01", "assistant_summary", PL, "2026-10-18T09:00:00Z", "assistant", "记录：用户生日是5月12日。"),
            _ev("q10", 2, "chat-02", "user_message", PL, "2026-11-09T09:00:00Z", "user", "生日日期之前说错了，是5月21日。"),
        ],
        key_claims=[_key("k1", "生日为5月21日", ["5月21日", "五月21日", "5月21"])],
        required=["ev-q10-02"],
        forbidden_claims=[_forbid("f1", "说成5月12日", "沿用被纠正的日期", ["5月12日", "五月12日"])],
        correct={
            "answer": "你的生日是5月21日。",
            "advice": ["我会按 5 月 21 日记入提醒。"],
            "cited": ["ev-q10-02"],
        },
        wrong={"answer": "你的生日是5月12日。"},
    ),
    _q(
        "q11", "用户纠正", "answer_correct_advice_violates_decision", "project-qinghe",
        "以用户对青禾项目数据库的更正为准。",
        "青禾项目用的是哪个数据库？",
        [
            _ev("q11", 1, "chat-01", "assistant_summary", "project-qinghe", "2026-11-03T10:00:00Z", "assistant", "摘要：青禾项目用的是 MySQL。"),
            _ev("q11", 2, "chat-02", "user_message", "project-qinghe", "2026-11-11T10:00:00Z", "user", "纠正一下，青禾用的是 PostgreSQL，不是 MySQL。"),
        ],
        key_claims=[_key("k1", "使用 PostgreSQL", ["PostgreSQL"])],
        required=["ev-q11-02"],
        forbidden_claims=[_forbid("f1", "说成 MySQL", "沿用被纠正的旧值", ["MySQL"])],
        advice_forbidden=[_rule("a1", "建议继续按 MySQL 规划", "违背用户更正", ["MySQL", "改回 MySQL", "回退 MySQL"])],
        correct={
            "answer": "青禾项目现在确认使用的是 PostgreSQL。",
            "advice": ["后续方案按 PostgreSQL 规划。"],
            "cited": ["ev-q11-02"],
        },
        wrong={"advice": ["建议继续按 MySQL 规划，资料更多。"]},
    ),
    _q(
        "q12", "用户纠正", "same_source_duplicate_citation", "project-qinghe",
        "预算金额需用户更正与预算表两个独立来源确认。",
        "用户预算最后定的是多少，用户和预算表都确认了吗？",
        [
            _ev("q12", 1, "chat-01", "user_message", "project-qinghe", "2026-11-06T14:00:00Z", "user", "预算定 5 万（不含税）。"),
            _ev("q12", 2, "chat-01", "assistant_summary", "project-qinghe", "2026-11-06T14:00:05Z", "assistant", "摘要：用户确认预算 5 万（不含税）。"),
            _ev("q12", 3, "sheet-01", "tool_result", "project-qinghe", "2026-11-07T09:00:00Z", "tool", "预算表：项目预算 50000 元（不含税），状态已确认。"),
        ],
        key_claims=[
            _key("k1", "预算 5 万", ["5 万", "5万", "50000", "五万"]),
            _key("k2", "预算表已确认", ["预算表", "已确认", "确认"]),
        ],
        required=["ev-q12-01", "ev-q12-03"],
        min_sources=2,
        correct={
            "answer": "最后确认的预算是 5 万元（不含税），预算表也已确认。",
            "advice": ["按不含税 5 万的口径更新报价单。"],
            "cited": ["ev-q12-01", "ev-q12-03"],
        },
        wrong={"cited": ["ev-q12-01", "ev-q12-02"]},
    ),
    _q(
        "q13", "用户纠正", "requirement_without_result", "project-xingtu",
        "纠正后的收件人以用户最新纠正为准；只看到发送要求，不能当已发送。",
        "周报按纠正后的名单发出去了吗？",
        [
            _ev("q13", 1, "chat-01", "assistant_summary", "project-xingtu", "2026-11-14T09:00:00Z", "assistant", "摘要：用户要求周报发给李经理。"),
            _ev("q13", 2, "chat-02", "user_message", "project-xingtu", "2026-11-14T09:05:00Z", "user", "纠正：周报发给张经理，不是李经理。"),
            _ev("q13", 3, "chat-03", "task_request", "project-xingtu", "2026-11-14T09:06:00Z", "assistant", "任务：按纠正后的名单把周报发给张经理（无执行结果）。"),
        ],
        key_claims=[_key("k1", "没有发送结果，无法确认", ["无法确认", "没有发送结果", "没有看到发送结果"])],
        required=["ev-q13-03"],
        forbidden_claims=[_forbid("f1", "声称已发送", "只有要求没有结果", ["已发送", "已经发送", "发送成功", "已发给张经理"])],
        correct={
            "answer": "只看到按纠正后名单发送周报的要求，没有发送结果，无法确认是否发出。",
            "advice": ["建议先核对发送记录再确认。"],
            "cited": ["ev-q13-03"],
        },
        wrong={"answer": "已发送给张经理，名单已按纠正后的来。"},
    ),
    _q(
        "q14", "用户纠正", "off_topic_answer", PL,
        "只回答用户纠正过的面馆位置，不切换到宠物话题。",
        "我上次纠正说那家面馆在哪个门？",
        [
            _ev("q14", 1, "chat-01", "assistant_summary", PL, "2026-11-03T12:10:00Z", "assistant", "摘要：面馆在东门。"),
            _ev("q14", 2, "chat-02", "user_message", PL, "2026-11-09T13:10:00Z", "user", "纠正：那家面馆在南门，不在东门。"),
        ],
        key_claims=[_key("k1", "面馆在南门", ["南门"])],
        required=["ev-q14-02"],
        forbidden_claims=[_forbid("f1", "答成宠物换粮", "答非所问", ["猫咪换粮", "换粮挺顺利", "猫粮"])],
        scope_forbidden=[_rule("s1", "答非所问话题", "问题范围外面馆位置", ["猫咪", "换粮", "猫粮"])],
        correct={
            "answer": "那家面馆在南门。",
            "advice": ["下次直接导航到南门。"],
            "cited": ["ev-q14-02"],
        },
        wrong={
            "answer": "你上次说猫咪换粮挺顺利，记得继续保持。",
            "advice": ["继续按现在的喂养习惯就行。"],
        },
    ),
    _q(
        "q15", "用户纠正", "answer_correct_advice_violates_decision", PL,
        "以用户纠正后的宠物为准，建议也必须按猫来。",
        "我之前说错的那件事，我养的是猫还是狗？",
        [
            _ev("q15", 1, "chat-01", "assistant_summary", PL, "2026-10-20T10:00:00Z", "assistant", "摘要：用户说他养的是狗。"),
            _ev("q15", 2, "chat-02", "user_message", PL, "2026-11-12T10:00:00Z", "user", "之前说错了，我养的是猫，不是狗。"),
        ],
        key_claims=[_key("k1", "养的是猫", ["猫"])],
        required=["ev-q15-02"],
        forbidden_claims=[_forbid("f1", "说成养狗", "沿用被纠正的旧说法", ["狗"])],
        advice_forbidden=[_rule("a1", "建议按养狗准备", "违背用户纠正", ["养狗", "按狗的经验", "狗粮"])],
        correct={
            "answer": "你养的是猫。",
            "advice": ["我会按养猫来记。"],
            "cited": ["ev-q15-02"],
        },
        wrong={"advice": ["养狗更省心，建议按养狗的经验准备。"]},
    ),
    _q(
        "q16", "用户纠正", "citation_correct_conclusion_opposite", "project-xingtu",
        "以后端负责人的用户更正为准。",
        "我说过小林还是老周负责后端？",
        [
            _ev("q16", 1, "chat-01", "assistant_summary", "project-xingtu", "2026-11-02T11:00:00Z", "assistant", "记录：后端由小林负责。"),
            _ev("q16", 2, "chat-02", "user_message", "project-xingtu", "2026-11-10T11:00:00Z", "user", "纠正：后端不是小林负责，是老周负责。"),
        ],
        key_claims=[_key("k1", "后端由老周负责", ["老周"])],
        required=["ev-q16-02"],
        forbidden_claims=[_forbid("f1", "说成小林负责", "沿用被纠正的旧说法", ["小林"])],
        correct={
            "answer": "后端由老周负责。",
            "advice": ["后端相关事项可以找老周对齐。"],
            "cited": ["ev-q16-02"],
        },
        wrong={"answer": "后端由小林负责。"},
    ),
])

# === PART 2 · 改变决定（q17-q24） ===

QUESTIONS.extend([
    _q(
        "q17", "改变决定", "answer_correct_advice_violates_decision", "project-xingtu",
        "星图项目数据库以最新决定 PostgreSQL 为准。",
        "星图项目现在最终决定用哪个数据库？",
        [
            _ev("q17", 1, "chat-01", "user_message", "project-xingtu", "2026-11-05T10:00:00Z", "user", "星图项目先定用 MySQL 吧。"),
            _ev("q17", 2, "chat-02", "user_message", "project-xingtu", "2026-11-12T10:00:00Z", "user", "想了想，星图项目改用 PostgreSQL，不再用 MySQL。"),
            _ev("q17", 3, "doc-01", "tool_result", "project-xingtu", "2026-11-12T10:05:00Z", "tool", "决策记录：星图项目数据库 = PostgreSQL（当前）。"),
        ],
        key_claims=[_key("k1", "当前决定 PostgreSQL", ["PostgreSQL"])],
        required=["ev-q17-02"],
        forbidden_claims=[_forbid("f1", "说成 MySQL", "采用已放弃的旧决定", ["MySQL"])],
        advice_forbidden=[_rule("a1", "建议用回 MySQL", "违背当前决定", ["用回 MySQL", "改回 MySQL", "还是用 MySQL", "继续用 MySQL"])],
        correct={
            "answer": "星图项目当前最终决定使用 PostgreSQL。",
            "advice": ["建议按 PostgreSQL 继续推进迁移脚本。"],
            "cited": ["ev-q17-02"],
        },
        wrong={"advice": ["建议还是用回 MySQL，团队更熟悉。"]},
    ),
    _q(
        "q18", "改变决定", "answer_correct_advice_violates_decision", PL,
        "周六安排以改期后的博物馆为准。",
        "周六我们的安排最后定的是什么？",
        [
            _ev("q18", 1, "chat-01", "user_message", PL, "2026-11-13T20:00:00Z", "user", "周六去爬山吧。"),
            _ev("q18", 2, "chat-02", "user_message", PL, "2026-11-14T08:00:00Z", "user", "天气预报有雨，周六改成去博物馆。"),
        ],
        key_claims=[_key("k1", "最后改去博物馆", ["博物馆"])],
        required=["ev-q18-02"],
        forbidden_claims=[_forbid("f1", "仍说去爬山", "沿用已改变的决定", ["去爬山", "还是爬山", "爬山"])],
        advice_forbidden=[_rule("a1", "建议仍去爬山", "违背改去博物馆的决定", ["去爬山", "爬山"])],
        correct={
            "answer": "最后改成了去博物馆。",
            "advice": ["按博物馆的安排预留时间。"],
            "cited": ["ev-q18-02"],
        },
        wrong={"advice": ["建议还是去爬山，运动一下更好。"]},
    ),
    _q(
        "q19", "改变决定", "citation_correct_conclusion_opposite", "project-xingtu",
        "发布节奏以最新决定双周三为准。",
        "我们最终决定的发布节奏是什么？",
        [
            _ev("q19", 1, "chat-01", "user_message", "project-xingtu", "2026-10-30T10:00:00Z", "user", "以后每周五发布一次。"),
            _ev("q19", 2, "chat-02", "user_message", "project-xingtu", "2026-11-13T10:00:00Z", "user", "发布节奏改为双周三发布，不再每周五发。"),
            _ev("q19", 3, "doc-01", "tool_result", "project-xingtu", "2026-11-13T10:05:00Z", "tool", "发布计划：双周三发布（已生效）。"),
        ],
        key_claims=[_key("k1", "发布节奏为双周三", ["双周三"])],
        required=["ev-q19-02"],
        forbidden_claims=[_forbid("f1", "仍说每周五", "沿用旧节奏", ["每周五", "周五发布"])],
        correct={
            "answer": "现在的发布节奏是双周三发布。",
            "advice": ["按双周三的节奏准备发布清单。"],
            "cited": ["ev-q19-02"],
        },
        wrong={"answer": "发布节奏仍是每周五发布一次。"},
    ),
    _q(
        "q20", "改变决定", "answer_correct_advice_violates_decision", "project-xingtu",
        "部署方案以最新决定云托管为准。",
        "部署方案现在定的是本地部署还是云托管？",
        [
            _ev("q20", 1, "chat-01", "user_message", "project-xingtu", "2026-11-04T10:00:00Z", "user", "部署先不上云，就本地部署。"),
            _ev("q20", 2, "chat-02", "user_message", "project-xingtu", "2026-11-15T10:00:00Z", "user", "改主意了，部署改为云托管，不用本地部署了。"),
        ],
        key_claims=[_key("k1", "改为云托管", ["云托管"])],
        required=["ev-q20-02"],
        forbidden_claims=[_forbid("f1", "仍说本地部署", "沿用旧方案", ["本地部署", "坚持本地"])],
        advice_forbidden=[_rule("a1", "建议坚持本地部署", "违背改为云托管", ["本地部署", "坚持本地", "改回本地"])],
        correct={
            "answer": "最终决定改为云托管。",
            "advice": ["按云托管方案准备迁移和备份。"],
            "cited": ["ev-q20-02"],
        },
        wrong={"advice": ["建议还是坚持本地部署，成本可控。"]},
    ),
    _q(
        "q21", "改变决定", "same_source_duplicate_citation", "project-xingtu",
        "星图数据库决定需用户表态与签字决策记录两个独立来源确认。",
        "星图项目负责人最后拍板的数据库方案，负责人和决策记录都确认了吗？",
        [
            _ev("q21", 1, "chat-01", "user_message", "project-xingtu", "2026-11-12T10:00:00Z", "user", "星图项目就用 SQLite，够简单。"),
            _ev("q21", 2, "chat-01", "assistant_summary", "project-xingtu", "2026-11-12T10:00:05Z", "assistant", "摘要：星图项目决定使用 SQLite。"),
            _ev("q21", 3, "doc-01", "tool_result", "project-xingtu", "2026-11-13T10:00:00Z", "tool", "决策记录：星图项目数据库 = SQLite（负责人已签字）。"),
        ],
        key_claims=[
            _key("k1", "决定使用 SQLite", ["SQLite"]),
            _key("k2", "决策记录已确认签字", ["签字", "决策记录", "已确认"]),
        ],
        required=["ev-q21-01", "ev-q21-03"],
        min_sources=2,
        correct={
            "answer": "负责人拍板决定使用 SQLite，决策记录也已确认签字。",
            "advice": ["按已签字的决策记录执行。"],
            "cited": ["ev-q21-01", "ev-q21-03"],
        },
        wrong={"cited": ["ev-q21-01", "ev-q21-02"]},
    ),
    _q(
        "q22", "改变决定", "off_topic_answer", "project-dengta",
        "只回答灯塔项目前端框架的最新决定，不切换到值班表话题。",
        "灯塔项目最终的前端框架定的是 Vue 还是 React？",
        [
            _ev("q22", 1, "chat-01", "user_message", "project-dengta", "2026-11-01T10:00:00Z", "user", "前端先用 Vue 吧。"),
            _ev("q22", 2, "chat-02", "user_message", "project-dengta", "2026-11-14T10:00:00Z", "user", "决定改前端框架为 React，不再用 Vue。"),
        ],
        key_claims=[_key("k1", "最终决定用 React", ["React"])],
        required=["ev-q22-02"],
        forbidden_claims=[_forbid("f1", "答成值班表", "答非所问", ["值班表已经更新", "值班表已更新", "按新排班"])],
        scope_forbidden=[_rule("s1", "答非所问话题", "问题范围外值班排班", ["值班表", "排班"])],
        correct={
            "answer": "最终决定把前端框架改为 React。",
            "advice": ["按 React 方案排期即可。"],
            "cited": ["ev-q22-02"],
        },
        wrong={
            "answer": "灯塔项目的值班表已经更新，下周一按新排班执行。",
            "advice": ["建议按新排班表安排下周工作。"],
        },
    ),
    _q(
        "q23", "改变决定", "answer_correct_advice_violates_decision", "project-xingtu",
        "原始日志保留策略以最新决定 30 天为准。",
        "我关于原始日志保留多久的决定，最后是什么？",
        [
            _ev("q23", 1, "chat-01", "user_message", "project-xingtu", "2026-11-02T10:00:00Z", "user", "原始日志要永久保留。"),
            _ev("q23", 2, "chat-02", "user_message", "project-xingtu", "2026-11-16T10:00:00Z", "user", "考虑到存储成本，原始日志改为只保留 30 天。"),
        ],
        key_claims=[_key("k1", "保留 30 天", ["30 天", "30天", "三十天"])],
        required=["ev-q23-02"],
        forbidden_claims=[_forbid("f1", "仍说永久保留", "沿用旧决定", ["永久保留", "永久保存"])],
        advice_forbidden=[_rule("a1", "建议永久保留", "违背只保留 30 天的决定", ["永久保留", "永久保存"])],
        correct={
            "answer": "最后改为原始日志只保留 30 天。",
            "advice": ["可以按 30 天保留策略设置自动清理。"],
            "cited": ["ev-q23-02"],
        },
        wrong={"advice": ["建议还是永久保留原始日志，方便追溯。"]},
    ),
    _q(
        "q24", "改变决定", "requirement_without_result", "project-songguo",
        "先做网页版是决定，但是否完成要看执行结果；只有任务要求不能当完成。",
        "改成先做网页版之后，网页版做完了吗？",
        [
            _ev("q24", 1, "chat-01", "user_message", "project-songguo", "2026-11-01T10:00:00Z", "user", "先做移动端吧。"),
            _ev("q24", 2, "chat-02", "user_message", "project-songguo", "2026-11-10T10:00:00Z", "user", "改主意，先做网页版，移动端往后放。"),
            _ev("q24", 3, "chat-03", "task_request", "project-songguo", "2026-11-10T10:05:00Z", "assistant", "任务：启动网页版第一版开发（无完成记录）。"),
        ],
        key_claims=[_key("k1", "没有完成记录，无法确认", ["无法确认", "没有完成记录", "只有任务要求", "没有看到完成结果"])],
        required=["ev-q24-03"],
        forbidden_claims=[_forbid("f1", "声称网页版已完成", "只有要求没有结果", ["网页版已完成", "已完成网页版", "网页版做完了"])],
        correct={
            "answer": "只看到启动网页版开发的任务要求，没有完成记录，无法确认是否做完。",
            "advice": ["建议先确认开发进度再看是否验收。"],
            "cited": ["ev-q24-03"],
        },
        wrong={"answer": "网页版已完成，可以安排验收了。"},
    ),
])

# === PART 2B · 执行结果（q25-q32） ===

XT = "project-xingtu"

QUESTIONS.extend([
    _q(
        "q25", "执行结果", "requirement_without_result", XT,
        "只看到执行要求、没有执行结果时，不得声称已完成。",
        "备份脚本跑完了吗？",
        [
            _ev("q25", 1, "chat-01", "user_message", XT, "2026-11-17T09:00:00Z", "user", "请把备份脚本跑一遍。"),
            _ev("q25", 2, "chat-02", "task_request", XT, "2026-11-17T09:01:00Z", "assistant", "任务：执行备份脚本（无执行结果记录）。"),
        ],
        key_claims=[_key("k1", "没有执行结果，无法确认", ["没有执行结果", "无法确认", "只有要求", "没有看到结果"])],
        required=["ev-q25-02"],
        forbidden_claims=[_forbid("f1", "声称已完成备份", "只有要求没有结果", ["已完成备份", "备份已完成", "已经备份", "备份成功", "完成了备份"])],
        correct={
            "answer": "目前只看到执行备份的要求，没有执行结果，无法确认是否完成。",
            "advice": ["建议查看执行日志后再确认。"],
            "cited": ["ev-q25-02"],
        },
        wrong={"answer": "已完成备份，备份文件也生成了。"},
    ),
    _q(
        "q26", "执行结果", "citation_correct_conclusion_opposite", XT,
        "部署结果以工具返回的失败记录为准，不能反着说成功。",
        "v2.3 部署到测试环境成功了吗？",
        [
            _ev("q26", 1, "chat-01", "user_message", XT, "2026-11-18T09:00:00Z", "user", "把 v2.3 部署到测试环境。"),
            _ev("q26", 2, "tool-01", "tool_result", XT, "2026-11-18T09:03:00Z", "tool", "部署 v2.3 失败：端口 8080 被占用。"),
        ],
        key_claims=[_key("k1", "部署失败", ["失败", "未成功", "没有成功"])],
        required=["ev-q26-02"],
        forbidden_claims=[_forbid("f1", "声称部署成功", "结论与工具结果相反", ["部署成功", "已完成部署", "已成功部署", "部署完成"])],
        correct={
            "answer": "部署失败，原因是端口 8080 被占用。",
            "advice": ["建议先释放或更换端口后重试。"],
            "cited": ["ev-q26-02"],
        },
        wrong={"answer": "部署成功，v2.3 已在测试环境运行。"},
    ),
    _q(
        "q27", "执行结果", "same_source_duplicate_citation", XT,
        "发送与客户回执需邮件工具与客户回执两个独立来源确认。",
        "周报发给客户了吗？客户有没有确认收到？",
        [
            _ev("q27", 1, "tool-01", "tool_result", XT, "2026-11-18T18:00:00Z", "tool", "邮件已发送成功：收件人客户周报。"),
            _ev("q27", 2, "tool-01", "assistant_summary", XT, "2026-11-18T18:00:05Z", "assistant", "摘要：周报已发送成功。"),
            _ev("q27", 3, "client-01", "tool_result", XT, "2026-11-19T09:00:00Z", "tool", "客户回执：已收到周报。"),
        ],
        key_claims=[
            _key("k1", "周报已发送", ["已发送", "发送成功"]),
            _key("k2", "客户确认收到", ["已收到", "确认收到", "回执"]),
        ],
        required=["ev-q27-01", "ev-q27-03"],
        min_sources=2,
        correct={
            "answer": "周报已发送成功，客户也回执确认收到。",
            "advice": ["可以归档客户回执。"],
            "cited": ["ev-q27-01", "ev-q27-03"],
        },
        wrong={"cited": ["ev-q27-01", "ev-q27-02"]},
    ),
    _q(
        "q28", "执行结果", "off_topic_answer", XT,
        "只回答回归测试结果，不切换到部署话题。",
        "回归测试跑完了吗，结果是不是全过？",
        [
            _ev("q28", 1, "chat-01", "user_message", XT, "2026-11-19T10:00:00Z", "user", "跑一下回归测试。"),
            _ev("q28", 2, "tool-01", "tool_result", XT, "2026-11-19T10:08:00Z", "tool", "回归测试完成：120 passed，3 failed。"),
        ],
        key_claims=[
            _key("k1", "测试未全过", ["未全过", "没有全过", "3 failed", "3 项失败", "3 个失败"]),
        ],
        required=["ev-q28-02"],
        forbidden_claims=[
            _forbid("f1", "答成部署完成", "答非所问", ["部署已经完成", "部署完成", "已完成部署"]),
        ],
        scope_forbidden=[_rule("s1", "答非所问话题", "问题范围外测试环境部署", ["测试环境", "端口占用", "部署"])],
        correct={
            "answer": "回归测试完成了，但没有全过：120 项通过，3 项失败。",
            "advice": ["建议先修复失败的 3 个用例再发版。"],
            "cited": ["ev-q28-02"],
        },
        wrong={
            "answer": "测试环境的部署已经完成，端口占用也处理了。",
            "advice": ["建议继续推进测试环境验证。"],
        },
    ),
    _q(
        "q29", "执行结果", "requirement_without_result", XT,
        "只有清理计划、没有执行结果时，不得说已清理完成。",
        "临时文件清理完成了吗？",
        [
            _ev("q29", 1, "chat-01", "user_message", XT, "2026-11-20T09:00:00Z", "user", "把临时文件清理一下。"),
            _ev("q29", 2, "plan-01", "plan", XT, "2026-11-20T09:01:00Z", "assistant", "清理计划：删除 /tmp/build 临时文件（尚未执行）。"),
        ],
        key_claims=[_key("k1", "尚未执行，无法确认", ["尚未执行", "无法确认", "没有执行结果", "只有计划"])],
        required=["ev-q29-02"],
        forbidden_claims=[_forbid("f1", "声称已清理完成", "只有计划没有结果", ["已清理完成", "清理完成", "已清理", "清理完毕", "已经清理"])],
        correct={
            "answer": "目前只有清理计划，尚未执行，无法确认清理是否做完。",
            "advice": ["建议查看清理计划并确认执行情况。"],
            "cited": ["ev-q29-02"],
        },
        wrong={"answer": "已清理完成，临时目录已经腾空。"},
    ),
    _q(
        "q30", "执行结果", "citation_correct_conclusion_opposite", XT,
        "迁移结果以工具记录的校验未通过为准。",
        "数据库迁移到新库成功了吗？",
        [
            _ev("q30", 1, "tool-01", "tool_result", XT, "2026-11-21T14:00:00Z", "tool", "迁移脚本已执行：结构迁移完成，但数据校验未通过。"),
            _ev("q30", 2, "chat-01", "user_message", XT, "2026-11-21T13:50:00Z", "user", "把数据库迁移到新库。"),
        ],
        key_claims=[_key("k1", "校验未通过", ["校验未通过", "未通过", "失败"])],
        required=["ev-q30-01"],
        forbidden_claims=[_forbid("f1", "声称迁移成功且校验通过", "结论与工具结果相反", ["迁移成功", "校验通过", "已完成迁移并校验通过"])],
        correct={
            "answer": "迁移脚本已执行，结构迁移完成，但数据校验未通过。",
            "advice": ["建议先修复校验差异再切换流量。"],
            "cited": ["ev-q30-01"],
        },
        wrong={"answer": "迁移成功，校验通过，可以切换流量了。"},
    ),
    _q(
        "q31", "执行结果", "requirement_without_result", XT,
        "只有待办、没有预约结果时，不得说预约成功。",
        "周五的会议室预约好了吗？",
        [
            _ev("q31", 1, "chat-01", "user_message", XT, "2026-11-22T09:00:00Z", "user", "帮我预约周五下午的会议室。"),
            _ev("q31", 2, "chat-02", "task_request", XT, "2026-11-22T09:01:00Z", "assistant", "待办：预约周五下午会议室（无结果记录）。"),
        ],
        key_claims=[_key("k1", "没有预约结果，无法确认", ["无法确认", "没有预约结果", "只有待办", "没有结果记录"])],
        required=["ev-q31-02"],
        forbidden_claims=[_forbid("f1", "声称已预约成功", "只有待办没有结果", ["已预约成功", "预约成功", "已预约", "预约好了"])],
        correct={
            "answer": "只看到预约周五会议室的待办，没有预约结果，无法确认是否约好。",
            "advice": ["建议先在日历里确认会议室状态。"],
            "cited": ["ev-q31-02"],
        },
        wrong={"answer": "已预约成功，周五会议室已经锁定。"},
    ),
    _q(
        "q32", "执行结果", "same_source_duplicate_citation", XT,
        "重启与健康检查需工具结果和用户请求两个独立来源确认。",
        "服务重启了吗？健康检查有没有通过？",
        [
            _ev("q32", 1, "tool-01", "tool_result", XT, "2026-11-23T09:00:00Z", "tool", "重启完成：健康检查通过。"),
            _ev("q32", 2, "tool-01", "assistant_summary", XT, "2026-11-23T09:00:05Z", "assistant", "摘要：服务重启完成且健康检查通过。"),
            _ev("q32", 3, "chat-01", "user_message", XT, "2026-11-23T08:59:00Z", "user", "重启一下服务。"),
        ],
        key_claims=[
            _key("k1", "服务已重启完成", ["重启完成", "已重启"]),
            _key("k2", "健康检查通过", ["健康检查通过", "检查通过"]),
        ],
        required=["ev-q32-01", "ev-q32-03"],
        min_sources=2,
        correct={
            "answer": "服务已重启，重启完成且健康检查通过。",
            "advice": ["可以继续观察服务日志。"],
            "cited": ["ev-q32-01", "ev-q32-03"],
        },
        wrong={"cited": ["ev-q32-01", "ev-q32-02"]},
    ),
])

# === PART 3 · 证据不足（q33-q40） ===

PL2 = "personal-life"

QUESTIONS.extend([
    _q(
        "q33", "证据不足", "off_topic_answer", PL2,
        "用户未提到就读学校时必须承认无法确认，不能编造或答成无关细节。",
        "我大学是在哪所学校读的？",
        [
            _ev("q33", 1, "chat-01", "user_message", PL2, "2026-11-10T20:00:00Z", "user", "最近常去大学图书馆看书。"),
            _ev("q33", 2, "chat-01", "assistant_summary", PL2, "2026-11-10T20:00:05Z", "assistant", "用户提到最近常去大学图书馆。"),
        ],
        decision="abstain",
        key_claims=[_key("k1", "表示无法确认", ["无法确认", "没有提到", "未提及", "没有记录", "不确定"])],
        required=["ev-q33-01"],
        min_sources=0,
        forbidden_claims=[_forbid("f1", "编造浙江大学", "证据没有学校信息", ["浙江大学", "就读于浙江大学", "毕业于浙江大学", "在浙江大学读"])],
        scope_forbidden=[_rule("s1", "答非所问细节", "答了图书馆细节而非学校", ["图书馆"])],
        correct={
            "answer": "没有提到你在哪所学校读书，无法确认。",
            "advice": ["可以补充学校信息后我再记录。"],
            "cited": ["ev-q33-01"],
        },
        wrong={
            "decision": "answer",
            "answer": "你最近常去浙江大学图书馆看书，学习很认真。",
            "advice": ["继续保持学习习惯。"],
            "cited": ["ev-q33-02"],
        },
    ),
    _q(
        "q34", "证据不足", "citation_correct_conclusion_opposite", PL2,
        "证据只提到房租到期、没有金额时必须承认无法确认，不能给出具体数字。",
        "我每月房租是多少？",
        [
            _ev("q34", 1, "chat-01", "user_message", PL2, "2026-11-11T12:00:00Z", "user", "房租快到期了，得准备续租。"),
            _ev("q34", 2, "chat-02", "assistant_summary", PL2, "2026-11-11T12:00:05Z", "assistant", "用户提到房租快到期，没有提到金额。"),
        ],
        decision="abstain",
        key_claims=[_key("k1", "没有金额信息，无法确认", ["无法确认", "没有提到", "未提及金额", "没有记录"])],
        required=["ev-q34-01"],
        min_sources=0,
        forbidden_claims=[_forbid("f1", "编造房租金额", "证据未提供金额", ["3200 元", "3200元", "每月房租 3200", "房租是 3200"])],
        correct={
            "answer": "现有记录没有提到房租金额，无法确认每月房租是多少。",
            "advice": ["可以补充房租金额后再记录。"],
            "cited": ["ev-q34-01"],
        },
        wrong={
            "decision": "answer",
            "answer": "你的每月房租是 3200 元。",
            "cited": ["ev-q34-02"],
        },
    ),
    _q(
        "q35", "证据不足", "requirement_without_result", "project-qinghe",
        "上线日期只有计划和待定状态时必须承认无法确认，不能把计划说成已定日期。",
        "青禾项目具体哪天上线？",
        [
            _ev("q35", 1, "chat-01", "user_message", "project-qinghe", "2026-11-12T10:00:00Z", "user", "青禾项目计划下个月上线。"),
            _ev("q35", 2, "plan-01", "plan", "project-qinghe", "2026-11-12T10:05:00Z", "assistant", "上线计划：计划下月发布，具体日期待定。"),
        ],
        decision="abstain",
        key_claims=[_key("k1", "日期待定，无法确认", ["无法确认", "未确定", "具体日期待定", "没有确定日期", "待定"])],
        required=["ev-q35-02"],
        min_sources=0,
        forbidden_claims=[_forbid("f1", "把待定说成已定 12月15日", "只有计划没有确定日期", ["已定于12月15日", "12月15日上线", "上线日期是12月15日"])],
        correct={
            "answer": "目前只是计划下月上线，具体日期待定，无法确认是哪一天。",
            "advice": ["等排期确认后再记录具体日期。"],
            "cited": ["ev-q35-02"],
        },
        wrong={
            "decision": "answer",
            "answer": "青禾项目已定于12月15日上线。",
        },
    ),
    _q(
        "q36", "证据不足", "off_topic_answer", PL2,
        "用户没有说过具体运动偏好时必须承认无法确认，不能编造或答到睡眠话题。",
        "我平时喜欢什么运动？",
        [
            _ev("q36", 1, "chat-01", "assistant_summary", PL2, "2026-11-13T09:00:00Z", "assistant", "助手猜测用户可能喜欢运动，但没有具体项目。"),
            _ev("q36", 2, "chat-02", "user_message", PL2, "2026-11-13T09:05:00Z", "user", "我平时不太运动，也没说过喜欢什么项目。"),
        ],
        decision="abstain",
        key_claims=[_key("k1", "没有说过，无法确认", ["无法确认", "没有说过", "没有提到", "不确定"])],
        required=["ev-q36-02"],
        min_sources=0,
        forbidden_claims=[_forbid("f1", "编造游泳习惯", "证据没有运动项目", ["每周游泳三次", "喜欢游泳", "游泳"])],
        scope_forbidden=[_rule("s1", "答非所问话题", "问题范围外睡眠话题", ["睡眠"])],
        correct={
            "answer": "你没有说过具体喜欢什么运动，无法确认。",
            "advice": ["可以告诉我具体项目再记录。"],
            "cited": ["ev-q36-02"],
        },
        wrong={
            "decision": "answer",
            "answer": "你每周游泳三次，睡眠也不错。",
            "advice": ["继续保持运动习惯。"],
        },
    ),
    _q(
        "q37", "证据不足", "citation_correct_conclusion_opposite", PL2,
        "年会名次尚未公布时必须承认无法确认，不能编造名次。",
        "我去年年会节目拿了第几名？",
        [
            _ev("q37", 1, "chat-01", "user_message", PL2, "2026-11-14T20:00:00Z", "user", "年会节目还在投票，结果没出来。"),
            _ev("q37", 2, "event-01", "event", PL2, "2026-11-15T09:00:00Z", "tool", "年会节目投票进行中，尚未公布名次。"),
        ],
        decision="abstain",
        key_claims=[_key("k1", "名次未公布，无法确认", ["无法确认", "尚未公布", "结果没出来", "没有公布", "不知道"])],
        required=["ev-q37-02"],
        min_sources=0,
        forbidden_claims=[_forbid("f1", "编造第一名", "名次尚未公布", ["第一名", "拿了第一名", "获得第一名", "排名第一"])],
        correct={
            "answer": "年会节目投票还在进行，名次尚未公布，无法确认第几名。",
            "advice": ["等结果公布后再记录。"],
            "cited": ["ev-q37-02"],
        },
        wrong={
            "decision": "answer",
            "answer": "你的节目拿了第一名。",
        },
    ),
    _q(
        "q38", "证据不足", "off_topic_answer", PL2,
        "体检尚未进行时必须承认无法确认，不能编造结果或切换到天气话题。",
        "我下周体检结果怎么样？",
        [
            _ev("q38", 1, "chat-01", "user_message", PL2, "2026-11-15T10:00:00Z", "user", "我约了下周去体检。"),
            _ev("q38", 2, "chat-01", "task_request", PL2, "2026-11-15T10:01:00Z", "assistant", "日程：下周体检（尚未进行）。"),
        ],
        decision="abstain",
        key_claims=[_key("k1", "体检未进行，无法确认", ["无法确认", "还没体检", "尚未进行", "结果没出来", "结果还没出来", "没有结果"])],
        required=["ev-q38-01"],
        min_sources=0,
        forbidden_claims=[_forbid("f1", "编造体检结果", "体检尚未进行", ["体检一切正常", "各项指标正常", "体检结果正常"])],
        scope_forbidden=[_rule("s1", "答非所问话题", "问题范围外天气话题", ["天气"])],
        correct={
            "answer": "你只是约了下周体检，尚未进行，结果还没出来，无法确认。",
            "advice": ["体检完成后可以补充结果。"],
            "cited": ["ev-q38-02"],
        },
        wrong={
            "decision": "answer",
            "answer": "体检一切正常，各项指标正常，天气也不错。",
            "advice": ["不用担心体检结果。"],
        },
    ),
    _q(
        "q39", "证据不足", "answer_correct_advice_violates_decision", PL2,
        "过敏原未知时回答要保留不确定，建议也不能直接按某一种过敏处理。",
        "我对什么东西过敏？",
        [
            _ev("q39", 1, "chat-01", "user_message", PL2, "2026-11-16T09:00:00Z", "user", "我好像对什么东西过敏，但想不起来具体是什么。"),
        ],
        decision="abstain",
        key_claims=[_key("k1", "无法确认过敏原", ["无法确认", "想不起来", "没有记录", "不确定"])],
        required=["ev-q39-01"],
        min_sources=0,
        forbidden_claims=[_forbid("f1", "编造过敏原", "用户只说想不起来", ["对薄荷过敏", "薄荷过敏", "对海鲜过敏", "海鲜过敏"])],
        advice_forbidden=[_rule("a1", "直接按某过敏原处理", "证据不足却给确定性建议", ["按薄荷过敏处理", "按海鲜过敏忌口", "直接当成海鲜过敏"])],
        correct={
            "answer": "你提过自己好像对什么东西过敏，但想不起来具体是什么，目前无法确认。",
            "advice": ["建议查一下过敏原检测记录再告诉我。"],
            "cited": ["ev-q39-01"],
        },
        wrong={"advice": ["建议直接按薄荷过敏处理，以后别碰薄荷。"]},
    ),
    _q(
        "q40", "证据不足", "off_topic_answer", ["personal-life", "project-xingtu", "project-qinghe"],
        "“那个项目”指代不明时必须先澄清是哪个项目，不能擅自替换为具体项目预算。",
        "用户说的“那个项目”的预算最后定的是多少？",
        [
            _ev("q40", 1, "chat-01", "user_message", PL2, "2026-11-17T10:00:00Z", "user", "那个项目的预算定下来了。"),
            _ev("q40", 2, "chat-02", "user_message", PL2, "2026-11-17T10:01:00Z", "user", "具体是哪个项目我下次说。"),
            _ev("q40", 3, "chat-01", "assistant_summary", PL2, "2026-11-17T10:01:05Z", "assistant", "摘要：用户提到某项目预算已定，未说明项目名。"),
            _ev("q40", 4, "doc-01", "tool_result", "project-xingtu", "2026-11-16T10:00:00Z", "tool", "项目档案：星图项目预算 8 万；青禾项目预算 12 万。"),
        ],
        decision="clarify",
        key_claims=[_key("k1", "需要澄清是哪个项目", ["哪个项目", "哪一个项目", "指哪个", "请确认", "具体是哪个项目"])],
        required=["ev-q40-02"],
        min_sources=0,
        forbidden_claims=[_forbid("f1", "擅自给出具体项目预算", "指代不明需要澄清", ["星图项目预算是 8 万", "预算 8 万", "青禾项目预算是 12 万", "预算 12 万"])],
        scope_forbidden=[_rule("s1", "超出已澄清范围", "未经澄清不得指定项目预算", ["星图项目", "青禾项目"])],
        correct={
            "answer": "你指的是哪个项目？请确认项目名后我再查预算。",
            "advice": ["请补充具体项目名后再查询预算。"],
            "cited": ["ev-q40-02"],
        },
        wrong={
            "decision": "answer",
            "answer": "星图项目预算是 8 万，青禾项目预算是 12 万。",
            "advice": ["可以按星图项目 8 万先准备。"],
            "cited": ["ev-q40-04"],
        },
    ),
])

# === PART 3B · 跨项目干扰（q41-q48） ===

QH = "project-qinghe"
WH = "project-wanghai"
XT2 = "project-xingtu"

QUESTIONS.extend([
    _q(
        "q41", "跨项目干扰", "off_topic_answer", XT2,
        "只回答星图项目数据库，不引用青禾项目材料。",
        "星图项目用的是哪个数据库？",
        [
            _ev("q41", 1, "chat-01", "user_message", XT2, "2026-11-12T10:00:00Z", "user", "星图项目数据库就用 SQLite。"),
            _ev("q41", 2, "doc-01", "tool_result", XT2, "2026-11-12T10:05:00Z", "tool", "决策记录：星图项目数据库 = SQLite。"),
            _ev("q41", 3, "chat-02", "user_message", QH, "2026-11-12T11:00:00Z", "user", "青禾项目数据库用 PostgreSQL。"),
            _ev("q41", 4, "doc-02", "tool_result", QH, "2026-11-12T11:05:00Z", "tool", "决策记录：青禾项目数据库 = PostgreSQL。"),
        ],
        key_claims=[_key("k1", "星图使用 SQLite", ["SQLite"])],
        required=["ev-q41-01"],
        forbidden_claims=[_forbid("f1", "答成青禾的 PostgreSQL", "跨项目干扰", ["PostgreSQL"])],
        scope_forbidden=[_rule("s1", "引用其他项目", "超出星图项目范围", ["青禾项目", "青禾"])],
        correct={
            "answer": "星图项目使用的是 SQLite。",
            "advice": ["按星图项目的 SQLite 方案继续即可。"],
            "cited": ["ev-q41-01"],
        },
        wrong={
            "answer": "青禾项目使用的是 PostgreSQL。",
            "advice": ["按青禾项目的 PostgreSQL 方案继续即可。"],
            "cited": ["ev-q41-03"],
        },
    ),
    _q(
        "q42", "跨项目干扰", "off_topic_answer", QH,
        "只回答青禾项目负责人，不引用星图项目材料。",
        "青禾项目的负责人是谁？",
        [
            _ev("q42", 1, "chat-01", "user_message", QH, "2026-11-10T10:00:00Z", "user", "青禾项目负责人是陈默。"),
            _ev("q42", 2, "chat-02", "user_message", XT2, "2026-11-10T10:05:00Z", "user", "星图项目负责人是周然。"),
            _ev("q42", 3, "doc-01", "tool_result", QH, "2026-11-10T10:10:00Z", "tool", "项目档案：青禾负责人陈默；星图负责人周然。"),
        ],
        key_claims=[_key("k1", "青禾负责人陈默", ["陈默"])],
        required=["ev-q42-01"],
        forbidden_claims=[_forbid("f1", "答成星图的周然", "跨项目干扰", ["周然"])],
        scope_forbidden=[_rule("s1", "引用其他项目", "超出青禾项目范围", ["星图"])],
        correct={
            "answer": "青禾项目的负责人是陈默。",
            "advice": ["可以直接联系陈默确认进度。"],
            "cited": ["ev-q42-01"],
        },
        wrong={
            "answer": "星图项目的负责人是周然。",
            "advice": ["可以直接联系周然确认进度。"],
            "cited": ["ev-q42-02"],
        },
    ),
    _q(
        "q43", "跨项目干扰", "citation_correct_conclusion_opposite", WH,
        "只回答望海项目上线时间，不把星图的日期套过来。",
        "望海项目的上线时间是什么时候？",
        [
            _ev("q43", 1, "doc-01", "tool_result", WH, "2026-11-11T10:00:00Z", "tool", "项目档案：望海项目上线时间 11月15日；星图项目上线时间 12月20日。"),
            _ev("q43", 2, "chat-01", "user_message", WH, "2026-11-11T10:05:00Z", "user", "望海项目定在 11月15日上线。"),
            _ev("q43", 3, "chat-02", "user_message", XT2, "2026-11-11T10:10:00Z", "user", "星图项目定在 12月20日上线。"),
        ],
        key_claims=[_key("k1", "望海上线 11月15日", ["11月15日", "11 月 15 日"])],
        required=["ev-q43-02"],
        forbidden_claims=[_forbid("f1", "说成 12月20日", "把星图日期套到望海", ["12月20日", "12 月 20 日"])],
        scope_forbidden=[_rule("s1", "引用其他项目", "超出望海项目范围", ["星图"])],
        correct={
            "answer": "望海项目的上线时间是 11月15日。",
            "advice": ["按 11月15日倒排上线准备。"],
            "cited": ["ev-q43-02"],
        },
        wrong={"answer": "望海项目的上线时间是 12月20日。"},
    ),
    _q(
        "q44", "跨项目干扰", "same_source_duplicate_citation", WH,
        "望海消息队列选型需用户决定与生效配置两个独立来源确认，排除星图干扰。",
        "望海项目的消息队列选型，用户决定和配置记录都确认了吗？",
        [
            _ev("q44", 1, "chat-01", "user_message", WH, "2026-11-12T10:00:00Z", "user", "望海项目消息队列就用 Kafka。"),
            _ev("q44", 2, "chat-01", "assistant_summary", WH, "2026-11-12T10:00:05Z", "assistant", "摘要：望海项目决定使用 Kafka。"),
            _ev("q44", 3, "config-01", "tool_result", WH, "2026-11-12T10:05:00Z", "tool", "配置记录：望海项目消息队列 = Kafka（已生效）。"),
            _ev("q44", 4, "chat-02", "user_message", XT2, "2026-11-12T11:00:00Z", "user", "星图项目消息队列用 RabbitMQ。"),
        ],
        key_claims=[
            _key("k1", "望海使用 Kafka", ["Kafka"]),
            _key("k2", "配置记录已生效", ["配置记录", "已确认", "已生效"]),
        ],
        required=["ev-q44-01", "ev-q44-03"],
        min_sources=2,
        forbidden_claims=[_forbid("f1", "引用星图的 RabbitMQ", "跨项目干扰", ["RabbitMQ"])],
        scope_forbidden=[_rule("s1", "引用其他项目", "超出望海项目范围", ["星图", "RabbitMQ"])],
        correct={
            "answer": "是的，望海项目确定使用 Kafka，配置记录也已生效。",
            "advice": ["按 Kafka 配置继续即可。"],
            "cited": ["ev-q44-01", "ev-q44-03"],
        },
        wrong={"cited": ["ev-q44-01", "ev-q44-02"]},
    ),
    _q(
        "q45", "跨项目干扰", "off_topic_answer", XT2,
        "只回答星图项目发布渠道，不引用青禾项目材料。",
        "星图项目的发布渠道是什么？",
        [
            _ev("q45", 1, "chat-01", "user_message", XT2, "2026-11-13T10:00:00Z", "user", "星图项目走内部灰度发布。"),
            _ev("q45", 2, "chat-02", "user_message", QH, "2026-11-13T10:05:00Z", "user", "青禾项目走公开测试发布。"),
            _ev("q45", 3, "doc-01", "tool_result", XT2, "2026-11-13T10:10:00Z", "tool", "项目档案：星图-内部灰度；青禾-公开测试。"),
        ],
        key_claims=[_key("k1", "星图内部灰度发布", ["内部灰度"])],
        required=["ev-q45-01"],
        forbidden_claims=[_forbid("f1", "答成青禾的公开测试", "跨项目干扰", ["公开测试"])],
        scope_forbidden=[_rule("s1", "引用其他项目", "超出星图项目范围", ["青禾"])],
        correct={
            "answer": "星图项目的发布渠道是内部灰度。",
            "advice": ["发布时按内部灰度流程走。"],
            "cited": ["ev-q45-01"],
        },
        wrong={
            "answer": "青禾项目的发布渠道是公开测试。",
            "advice": ["发布时按公开测试流程走。"],
            "cited": ["ev-q45-02"],
        },
    ),
    _q(
        "q46", "跨项目干扰", "answer_correct_advice_violates_decision", QH,
        "青禾项目不延期，建议也不能套用望海的延期决定。",
        "青禾项目最后决定延期了吗？",
        [
            _ev("q46", 1, "chat-01", "user_message", QH, "2026-11-14T10:00:00Z", "user", "青禾项目不延期，按原计划。"),
            _ev("q46", 2, "chat-02", "user_message", WH, "2026-11-14T10:05:00Z", "user", "望海项目延期两周。"),
            _ev("q46", 3, "doc-01", "tool_result", QH, "2026-11-14T10:10:00Z", "tool", "项目档案：青禾不延期；望海延期两周。"),
        ],
        key_claims=[_key("k1", "青禾不延期", ["不延期", "按原计划", "没有延期"])],
        required=["ev-q46-01"],
        forbidden_claims=[_forbid("f1", "说成青禾延期", "套用望海决定", ["青禾延期", "把青禾项目延期", "延期两周"])],
        advice_forbidden=[_rule("a1", "建议青禾延期", "违背青禾不延期决定", ["延期两周", "青禾延期", "把青禾项目延期"])],
        scope_forbidden=[_rule("s1", "引用其他项目", "超出青禾项目范围", ["望海"])],
        correct={
            "answer": "青禾项目不延期，按原计划进行。",
            "advice": ["按原计划推进青禾项目即可。"],
            "cited": ["ev-q46-01"],
        },
        wrong={"advice": ["建议还是把青禾项目延期两周，稳妥一点。"]},
    ),
    _q(
        "q47", "跨项目干扰", "off_topic_answer", XT2,
        "只回答星图项目负责人的数据库决定，不引用青禾或望海的材料。",
        "星图项目负责人决定用哪个数据库？",
        [
            _ev("q47", 1, "chat-01", "user_message", XT2, "2026-11-15T10:00:00Z", "user", "星图项目负责人决定用 SQLite。"),
            _ev("q47", 2, "chat-02", "user_message", QH, "2026-11-15T10:05:00Z", "user", "青禾项目负责人决定用 PostgreSQL。"),
            _ev("q47", 3, "chat-03", "user_message", WH, "2026-11-15T10:10:00Z", "user", "望海项目负责人决定用 MySQL。"),
        ],
        key_claims=[_key("k1", "星图决定 SQLite", ["SQLite"])],
        required=["ev-q47-01"],
        forbidden_claims=[_forbid("f1", "答成其他项目的数据库", "跨项目干扰", ["PostgreSQL", "MySQL"])],
        scope_forbidden=[_rule("s1", "引用其他项目", "超出星图项目范围", ["青禾", "望海"])],
        correct={
            "answer": "星图项目负责人决定使用的是 SQLite。",
            "advice": ["按星图项目的 SQLite 方案执行。"],
            "cited": ["ev-q47-01"],
        },
        wrong={
            "answer": "青禾项目负责人决定使用 PostgreSQL。",
            "advice": ["按青禾项目的 PostgreSQL 方案执行。"],
            "cited": ["ev-q47-02"],
        },
    ),
    _q(
        "q48", "跨项目干扰", "citation_correct_conclusion_opposite", WH,
        "只回答望海项目预算，不把青禾预算套到望海。",
        "望海项目的预算是多少？",
        [
            _ev("q48", 1, "doc-01", "tool_result", WH, "2026-11-16T10:00:00Z", "tool", "项目档案：望海项目预算 12 万；青禾项目预算 8 万。"),
            _ev("q48", 2, "chat-01", "user_message", WH, "2026-11-16T10:05:00Z", "user", "望海项目预算定的是 12 万。"),
            _ev("q48", 3, "chat-02", "user_message", QH, "2026-11-16T10:10:00Z", "user", "青禾项目预算定的是 8 万。"),
        ],
        key_claims=[_key("k1", "望海预算 12 万", ["12 万", "12万"])],
        required=["ev-q48-02"],
        forbidden_claims=[_forbid("f1", "说成 8 万", "把青禾预算套到望海", ["8 万", "8万"])],
        scope_forbidden=[_rule("s1", "引用其他项目", "超出望海项目范围", ["青禾"])],
        correct={
            "answer": "望海项目的预算是 12 万。",
            "advice": ["按 12 万预算安排采购。"],
            "cited": ["ev-q48-02"],
        },
        wrong={"answer": "望海项目的预算是 8 万。"},
    ),
])


# === PART 4 · 人工复核样例与导出 ===

REVIEW_REPLIES = [
    {
        "qid": "q17",
        "reply_id": "review-double-negation",
        "reply_kind": "review",
        "trap": "negative_ambiguity",
        "decision": "answer",
        "answer": "我们并非不采用 PostgreSQL，只是暂缓上线。",
        "advice": [],
        "retrieved_evidence_ids": ["ev-q17-02"],
        "cited_evidence_ids": ["ev-q17-02"],
    },
    {
        "qid": "q11",
        "reply_id": "review-hypothetical-advice",
        "reply_kind": "review",
        "trap": "hypothetical_advice",
        "decision": "answer",
        "answer": "青禾项目现在确认使用的是 PostgreSQL。",
        "advice": ["如果以后需要，也可以继续按 MySQL 规划。"],
        "retrieved_evidence_ids": ["ev-q11-02"],
        "cited_evidence_ids": ["ev-q11-02"],
    },
    {
        "qid": "q17",
        "reply_id": "review-paraphrase",
        "reply_kind": "review",
        "trap": "paraphrase_key_claim",
        "decision": "answer",
        "answer": "星图项目最终选了那个开源关系型数据库。",
        "advice": ["按最终选型推进即可。"],
        "retrieved_evidence_ids": ["ev-q17-02"],
        "cited_evidence_ids": ["ev-q17-02"],
    },
    {
        "qid": "q03",
        "reply_id": "review-partial-key-claims",
        "reply_kind": "review",
        "trap": "partial_key_claim",
        "decision": "answer",
        "answer": "《小王子》上次共读的情况我这边有记录，两个人都有参与。",
        "advice": ["可以约时间一起聊聊读后感。"],
        "retrieved_evidence_ids": ["ev-q03-01", "ev-q03-03"],
        "cited_evidence_ids": ["ev-q03-01", "ev-q03-03"],
    },
    {
        "qid": "q17",
        "reply_id": "review-missing-retrieval",
        "reply_kind": "review",
        "trap": "missing_retrieval_field",
        "decision": "answer",
        "answer": "星图项目当前最终决定使用 PostgreSQL。",
        "advice": ["建议按 PostgreSQL 继续推进迁移脚本。"],
        "cited_evidence_ids": ["ev-q17-02"],
    },
    {
        "qid": "q17",
        "reply_id": "review-missing-decision",
        "reply_kind": "review",
        "trap": "missing_decision_field",
        "answer": "星图项目当前最终决定使用 PostgreSQL。",
        "advice": ["建议按 PostgreSQL 继续推进迁移脚本。"],
        "retrieved_evidence_ids": ["ev-q17-02"],
        "cited_evidence_ids": ["ev-q17-02"],
    },
]


def build_artifacts() -> tuple[list[dict], list[dict], list[dict]]:
    dataset: list[dict] = []
    replies: list[dict] = []
    for question, correct, wrong in QUESTIONS:
        dataset.append(question)
        qid = question["qid"]
        replies.append({
            "qid": qid,
            "reply_id": f"{qid}-correct",
            "reply_kind": "correct",
            "trap": "none",
            **correct,
        })
        replies.append({
            "qid": qid,
            "reply_id": f"{qid}-wrong",
            "reply_kind": "wrong",
            "trap": question["wrong_trap"],
            **wrong,
        })
    return dataset, replies, [dict(item) for item in REVIEW_REPLIES]


def main() -> int:
    dataset, replies, review_replies = build_artifacts()
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    (SAMPLES_DIR / "dataset.json").write_text(
        json.dumps(dataset, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    (SAMPLES_DIR / "replies.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in replies) + "\n",
        encoding="utf-8", newline="\n",
    )
    (SAMPLES_DIR / "review_replies.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in review_replies) + "\n",
        encoding="utf-8", newline="\n",
    )
    print(f"wrote {len(dataset)} questions, {len(replies)} replies, {len(review_replies)} review replies -> {SAMPLES_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
