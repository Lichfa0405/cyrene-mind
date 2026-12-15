"""One offline, subtractive filter for already audited recall hits.

This is a test of a few Chinese value *shapes*, not an entailment model.
It cannot recover a missed record, infer a date from "created_at", or decide
an unmarked conflict by recency. No access to whole corpora, labels or scores.
"""

from __future__ import annotations

import re

from cyrene_mind.domain.models import RecallHit
from cyrene_mind.domain.text import query_terms

_HISTORY = re.compile(r"最早|第一次|初次|最初|以前|之前|当时|原来|原先|曾经|过去|历次|变化")
_OLD = re.compile(r"原定|原本|最初|以前|之前|原来|原先|旧版|曾经|过去")
_NEW = re.compile(r"现在|目前|如今|当前|最新|改[为成至到在]|换[成到]|调整[为到]|更新[为至]")
_PENDING = re.compile(
    r"待定|未定|另行通知|待确认|待公布|尚未|还没|未知|未提供|未提及|未确认|未确定|未公布|没[写说提定]|不清楚|暂无|尚无|并非|不是"
)
_END = re.compile(r"结束|收尾|截止|散会|散场|到几点")
_START = re.compile(r"开始|开场|开讲|开幕|启程")

_NUM = r"[0-9零〇一二两三四五六七八九十百千万]+"
_CLOCK = rf"(?:(?<!\d)(?:[01]?\d|2[0-3])[:：][0-5]\d|{_NUM}\s*[点时](?!长|间|小))"
_RANGE = re.compile(rf"{_CLOCK}\s*[-–~至到]\s*{_CLOCK}")
_DATE = rf"(?:{_NUM}月{_NUM}[号日]?|{_NUM}[号日](?!楼|室|房|线)|\d{{4}}[-/.]\d{{1,2}}[-/.]\d{{1,2}}|(?:星期|周|礼拜)[一二三四五六日天]|[昨今明后]天)"
# "Arranged for Tuesday" is not a venue, even though 在 is also spatial.
_PLACE = (
    r"(?:地址|地点|场地|会场)(?:是|在|为|[：:]).{2,}"
    rf"|(?:住在|家乡在|改到|改在|搬到|设在|移至|安排在|定在|举办于)(?!{_DATE}|{_CLOCK}|[上下]午).{{2,}}"
    r"|楼|室|厅|馆|礼堂|公司|中心|公园|广场|大厦|校区|[东西南北]门|线上"
)
# Ask for a field AND require a compatible value, not the same words.
_FORMS = (
    (r"几点|几时|时刻", _CLOCK),
    (r"几号(?!楼|室|房|线)|哪一?天|几月|日期|星期几|周几", _DATE),
    (r"什么时候|啥时候|何时|什么时间", _CLOCK + "|" + _DATE),
    (r"多久|多长时间|时长", rf"(?:{_NUM}|半)\s*(?:分钟|小时|天|秒|刻钟)"),
    (
        r"多少钱|多少元|价格|费用|收费|价钱|金额|预算|单价",
        rf"(?:{_NUM}\s*(?:元|块|圆|万元)|[¥￥$]\s*{_NUM}|免费|不收费|免票|无需付费|不花钱|不收钱)",
    ),
    (r"(?:电话|联系方式|手机号|热线)(?=是|什么|多少|几|[?？]|$)", r"\d(?:[\d -]{4,})\d"),
    (
        r"密码|口令|编号|编码|邮编|号码|(?:代码|号)(?:是|为)?(?:多少|什么)",
        r"(?:密码|口令|暗号|编号|编码|邮编|号(?:码)?|代码|码)[是为：:叫做 ]*[A-Za-z0-9_-]{2,}"
        r"|(?:密码|口令|暗号)(?:是|为|[：:])[^\s]{2,}",
    ),
    (
        r"谁.{0,4}(?:负责|带队|主持|对接)|(?:负责[人者]|联系人|主持人|领队|带队|对接人).{0,4}谁",
        r"(?:负责人|联系人|主持人|领队|对接人|由|交给|找)[：:是为 ]*[^，。；\s]{2,}|.{2,}(?:负责(?!人)|带队|主持(?!人)|对接(?!人))",
    ),
    (r"地点|地址|会场|场地|哪间|哪栋|哪个教室|在哪(?:里|儿|[?？]|$)|什么地方", _PLACE),
)
_RULES = tuple((re.compile(ask), re.compile(value)) for ask, value in _FORMS)
_GENERIC = re.compile(
    r"请问|关于|我们|现在|目前|最新|活动|会议|讲座|比赛|项目|什么|多少|怎么|开始|结束|负责|[我的在哪是要几谁]"
)


def _supports(content: str, form: re.Pattern[str], question: str) -> bool:
    # A pending location need not invalidate an asserted time in another clause.
    for clause in re.split(r"[，,。；;！!\n]", content):
        if _PENDING.search(clause) or re.search(r"[?？]", clause):
            continue
        if not form.search(clause):
            continue
        if form.pattern == _CLOCK and not _RANGE.search(clause):
            if _END.search(question) and not _END.search(clause):
                continue
            if _START.search(question) and _END.search(clause) and not _START.search(clause):
                continue
        return True
    return False


def select_hits(question: str, hits: tuple[RecallHit, ...]) -> tuple[RecallHit, ...]:
    """Return original hits in order. Never guess from an unrelated top score."""
    if not hits or _HISTORY.search(question):
        return hits

    live = tuple(h for h in hits if not h.memory.superseded_by)
    if _NEW.search(question) and any(_NEW.search(h.memory.content) for h in live):
        live = tuple(
            h for h in live if not _OLD.search(h.memory.content) or _NEW.search(h.memory.content)
        )

    question = re.sub(r"电话号(?:码)?|手机号(?:码)?", "电话", question)
    fields = [(ask, value) for ask, value in _RULES if ask.search(question)]
    if len(fields) != 1:
        # Unknown or compound question: don't equate a failed parse with absence.
        return live

    ask, value = fields[0]
    topic = _GENERIC.sub(" ", ask.sub(" ", question))
    anchors = [term for term in query_terms(topic) if len(term) >= 2]
    related = tuple(h for h in live if any(t in h.memory.content.casefold() for t in anchors))
    # Do not veto a paraphrase just because no hit repeats a topic bigram.
    # If the subject is identifiable, don't borrow another event's value.
    return tuple(h for h in (related or live) if _supports(h.memory.content, value, question))
