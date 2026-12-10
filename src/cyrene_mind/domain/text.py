"""Deterministic query tokenisation shared by ranking and the repositories.

为什么单独一层：召回的打分发生在适配器（取候选）与应用层（精排）两处。两边
如果各写一套分词，中文上必然分叉——适配器按空白切出整句一个词，整句几乎不
可能出现在正文里，分数全 0，排序退化成按 id 字典序。这正是 2026-12-05 影子
实测里「Core 头三条全跑偏」的成因。

放在 domain 的原因：domain 不依赖任何外层，application 与 adapters 都能引，
不存在反向依赖。

规则
----
· ASCII 词与数字按整词匹配
· 连续 CJK 串切重叠二元组（单字串保持单字）
· 去重，保序
"""

from __future__ import annotations

import re
from typing import Final

CJK_RANGES: Final = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
TERM_RE: Final = re.compile(rf"[a-z0-9]+|[{CJK_RANGES}]+")


def is_cjk(run: str) -> bool:
    """Whether ``run`` starts inside a CJK block."""
    first = run[0]
    return (
        "\u3400" <= first <= "\u4dbf"
        or "\u4e00" <= first <= "\u9fff"
        or "\uf900" <= first <= "\ufaff"
    )


def cjk_bigrams(run: str) -> tuple[str, ...]:
    """Overlapping bigrams for a CJK run; a single character stays itself."""
    if len(run) < 2:
        return (run,)
    return tuple(run[index : index + 2] for index in range(len(run) - 1))


def query_terms(query: str) -> tuple[str, ...]:
    """Split ``query`` into deduplicated matching terms, order preserved."""
    terms: list[str] = []
    seen: set[str] = set()
    for match in TERM_RE.finditer(query.casefold()):
        run = match.group(0)
        pieces = cjk_bigrams(run) if is_cjk(run) else (run,)
        for piece in pieces:
            if piece not in seen:
                seen.add(piece)
                terms.append(piece)
    return tuple(terms)


def keyword_score(content: str, terms: tuple[str, ...]) -> tuple[float, tuple[str, ...]]:
    """Return ``(matched_ratio, matched_terms)`` for one record's text."""
    if not terms:
        return 0.0, ()
    folded = content.casefold()
    matched = tuple(term for term in terms if term in folded)
    return len(matched) / len(terms), matched
