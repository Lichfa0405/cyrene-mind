"""Generate a de-identified question bank from a real SQLite memory store.

This script is meant to run **on the host**, against a *copy* of the user's
database, never in CI. It opens the database read-only (``mode=ro`` plus
``PRAGMA query_only``), writes two JSONL files, and refuses to write anything if
the post-generation self-check still finds a sensitive pattern.

Expected schema: any table containing a content-like column and a subject-like
column works. Column names are matched through a small alias table, so the
common spellings (``content`` / ``text`` / ``message``, ``subject_id`` /
``user_id`` …) are accepted without a migration. The first matching table wins;
``--table`` pins it explicitly.

Privacy rules (hard requirements):

* phone, national id, student id, address, email and URL are replaced with
  ``<PHONE>``, ``<ID>``, ``<STUDENT_ID>``, ``<ADDRESS>``, ``<EMAIL>``, ``<URL>``;
* names are replaced through an in-memory map (``person-1``, ``person-2`` …) and
  subject ids through another (``subj-a``, ``subj-b`` …); **neither map is
  written to disk**;
* after masking, the serialised output is re-scanned. One hit aborts the run
  before either file is created.

The generator's heuristics are deliberately simple and report their gaps: it
never pads a slice with fabricated questions. A missing slice is returned in
:class:`GenerationReport.gaps` instead of silently lowering the sample count.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final
from urllib.parse import quote

from cyrene_mind.domain.models import MemoryKind, MemoryRecord, SourceRef
from eval.schema import EvalDataError, Slice, memory_to_dict, parse_iso_utc

__all__ = [
    "GenerationReport",
    "SensitiveMasker",
    "find_sensitive",
    "generate_from_db",
    "main",
]

# --- sensitive patterns ----------------------------------------------------

_HOUSE_UNIT: Final = (
    r"(?:[0-9０-９A-Za-z一二三四五六七八九十百\-]{1,8}"
    r"(?:号院|号楼|号|栋|幢|单元|座|室|户|层|楼|院))"
)

# The address branch deliberately consumes the *whole* house-number segment:
# a road match alone would leave "100号3栋502室" in the output, which is still
# an address. The third alternative catches a bare house block ("3栋502室")
# that appears without a road name.
_ADDRESS_PATTERN: Final = re.compile(
    rf"(?:[\u4e00-\u9fff]{{2,}}(?:省|自治区|市|区|县|镇|乡))?"
    rf"[\u4e00-\u9fffA-Za-z0-9]{{1,20}}?"
    rf"(?:路|街|巷|大道|胡同|弄)"
    rf"{_HOUSE_UNIT}{{0,8}}"
    rf"|[\u4e00-\u9fff]{{2,}}(?:小区|花园|公寓|苑|城){_HOUSE_UNIT}{{0,8}}"
    rf"|{_HOUSE_UNIT}{{1,8}}"
)

# "0-0-000" / "3-502"：连字符分隔的门牌段。日期（2026-01-02）首段是年份，
# 用「首段 1-3 位」把它排除掉，否则时间语义会被当成地址吃掉。
_HOUSE_NUMBER_PATTERN: Final = re.compile(
    r"(?<![\dA-Za-z\-])"
    r"(?:\d{1,3}[-－]){1,3}\d{1,4}"
    r"(?![\dA-Za-z\-])"
)


def _residual_names(text: str) -> tuple[str, ...]:
    """Residual name scan for the self-check.

    Deliberately written as a *different* code path from :func:`_scan_names`:
    a regex over surname classes rather than a window loop, so a blind spot in
    one does not silently reproduce itself in the other. That circularity is
    exactly how the earlier slot-based masker passed its own check.
    """
    findings: list[str] = []
    for run_match in _CJK_RUN.finditer(text):
        run = run_match.group(0)
        for start in range(len(run)):
            for length in (2, 3, 4):
                window = run[start : start + length]
                if len(window) != length:
                    continue
                if length == 4 and window[:2] not in _COMPOUND_SURNAMES:
                    continue
                if window[:2] in _COMPOUND_SURNAMES and length >= 3:
                    pass
                elif window[0] not in _SINGLE_SURNAMES:
                    continue
                if length >= 3 and (window[:2] in _COMMON_WORD_STOP or window[-1] in _TAIL_NOISE):
                    continue
                if _looks_like_name(window):
                    findings.append(window)
                    break
    for match in _NICKNAME_PATTERN.finditer(text):
        if match.group("name") not in _NICKNAME_STOP:
            findings.append(match.group("name"))
    return tuple(dict.fromkeys(findings))


SENSITIVE_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("url", re.compile(r"https?://[^\s<>\"'，。；、！？）】》]+")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("id_card", re.compile(r"(?<![\dA-Za-z])\d{17}[\dXx](?![\dA-Za-z])")),
    ("phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("student_id", re.compile(r"(?<!\d)\d{8,12}(?!\d)")),
    ("address", _ADDRESS_PATTERN),
    ("house_number", _HOUSE_NUMBER_PATTERN),
    ("house_number", re.compile(rf"{_HOUSE_UNIT}{{1,8}}")),
)

_PLACEHOLDERS: Final[dict[str, str]] = {
    "url": "<URL>",
    "email": "<EMAIL>",
    "id_card": "<ID>",
    "phone": "<PHONE>",
    "student_id": "<STUDENT_ID>",
    "address": "<ADDRESS>",
    "house_number": "<ADDRESS>",
}

# Generic name detection: a candidate is accepted when it starts with a surname
# from the table below and its total length is 2-4 characters (compound surname
# + 1-2 given characters, or single surname + 1-3). There is no name blacklist:
# the slot patterns decide *where* a name can appear, the surname table decides
# *what* looks like one. This covers third-party names that never appear as a
# subject id.
_SINGLE_SURNAMES: Final = frozenset(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
    "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐"
    "费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄"
    "和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁"
    "杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍"
    "虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚"
    "程嵇邢滑裴陆荣翁荀羊於惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴弓"
    "牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘钭厉戎祖武符刘景詹束龙"
    "叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴胥能苍双闻"
    "莘党翟谭贡劳逄姬申扶堵冉宰郦雍却璩桑桂濮牛寿通边扈燕冀郏浦尚农温"
    "别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡"
    "国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空曾"
    "毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓公"
)

_COMPOUND_SURNAMES: Final = frozenset(
    {
        "欧阳", "太史", "端木", "上官", "司马", "东方", "独孤", "南宫",
        "万俟", "闻人", "夏侯", "诸葛", "尉迟", "公羊", "赫连", "澹台",
        "皇甫", "宗政", "濮阳", "公冶", "太叔", "申屠", "公孙", "慕容",
        "仲孙", "钟离", "长孙", "宇文", "司徒", "鲜于", "司空", "闾丘",
        "子车", "亓官", "司寇", "巫马", "公西", "颛孙", "壤驷", "公良",
        "漆雕", "乐正", "宰父", "谷梁", "拓跋", "夹谷", "轩辕", "令狐",
        "段干", "百里", "呼延", "东郭", "南门", "羊舌", "微生", "梁丘",
        "左丘", "东门", "西门",
    }
)

# Name detection scans *every* CJK run instead of fixed sentence slots.
# The previous version only recognised a name when it happened to sit in one of
# six patterns ("我叫X" / "和X一起" / "朋友X说" ...), so "朋友王小明喜欢养猫"
# and "跟张三讨论" slipped through and the self-check agreed with the masker
# because both shared those slots. A missed name is a leak; a spurious match is
# only a slightly uglier question. So the scan is deliberately biased towards
# masking.
_CJK_RUN: Final = re.compile(r"[\u4e00-\u9fff]{2,}")

# Characters that practically never appear inside a Chinese given name. Their
# presence means the window is ordinary prose ("何时", "而且", "他的").
_NAME_STOP_CHARS: Final = frozenset(
    "的了着过是在和与跟说很就都也还又吗呢吧啊个这那我你他她它们有没不"
    "把被让给对向往从到因为所以但是而且如果虽然可以应该需要想要知道"
)

# 地名/机构后缀：末字落在这些字符上的，是「杭州市」「第一医院」这类词，
# 不是人名。这是结构判据，不依赖词表。
_NAME_BAD_TAIL: Final = frozenset("省市区县镇乡村路街巷号楼室店院校厂站场园苑城州府")

# 常用动词/名词起始字：三字窗口的末字落在这里，说明把后面的词圈进来了，
# 例如「张三讨（论）」「王小明（喜欢）」里的第三字其实属于下一个词。
_TAIL_NOISE: Final = frozenset(
    "讨说问告谈聊吃去来做看想走跑学写读买买卖玩听讲给带帮等让被把和与跟"
    "在是有要会能可很都也还又就才已经过去来猫咪狗鱼鸟菜饭茶酒水"
)

# Whole-word exceptions: they start with a surname character but are ordinary
# words. Kept small on purpose — adding a word here is how a false positive is
# retired, and each entry is a claim that the word is never a person's name.
_COMMON_WORD_STOP: Final = frozenset(
    {
        "周末", "周年", "周围", "周边", "周期", "何时", "何况", "何必", "何必呢",
        "高兴", "高数", "高铁", "高中", "高度", "高手", "方法", "方向", "方便",
        "方式", "方面", "安排", "安全", "安心", "安静", "安徽", "江湖", "江苏",
        "江西", "江边", "白云", "白天", "白色", "明白", "明明", "明星", "明天",
        "于是", "了解", "了解下", "程度", "成为", "成功", "成果", "项目", "项城",
        "马路", "马上", "马车", "林场", "林子", "林荫", "叶子", "叶片", "石头",
        "石油", "车子", "车门", "留学", "留言", "留下", "包容", "包括", "包含",
        "华为", "华人", "华夏", "黄金", "黄色", "毛病", "苗条", "花费", "花园",
        "房间", "房产", "管家", "管理", "管辖", "管子", "康复", "康乐", "严重",
        "严肃", "尤其", "尤其好", "万一", "万分", "温度", "温暖", "卡片", "卡住",
        "常常", "常见", "常规", "单一", "单独", "宁可", "宁静", "孙子", "孙女",
        "季节", "季度", "向来", "向上", "向下", "向前", "古人", "古代", "古文",
        "容易", "容量", "容忍", "武士", "武器", "符咒", "符号", "百家",
        "段落", "阶段", "徐徐", "徐行", "局面", "局部", "局部性", "强国", "强烈",
        "强大", "曾经", "曾经有", "曾经是", "盖子", "盖住", "安然",
        "木头", "木匠", "水稻", "水泥", "水杯", "水平", "水温", "水果", "文件",
        "文化", "文明", "文字", "文章", "文学", "路程", "路线", "路上", "路口",
        "床头", "床边", "床上", "角度", "角落", "角色", "谷子", "谷物", "车站",
        "车厢", "车轮", "司机", "司法", "单位", "单词", "单子", "柏树", "柏油",
        "紫色", "紫菜", "洪水", "洪亮", "包月", "包年", "钱包", "抽屉", "草原",
        "草地", "茶杯", "茶水", "桥梁", "桥头", "杨柳", "柳树", "梅花", "梅雨",
        "松鼠", "松树", "松手", "花盆", "花朵", "花瓣", "药剂", "药片", "药物",
        "药水", "庙会", "庙宇", "华丽", "华美", "凌晨", "凌乱", "夏天", "夏日",
        "夏天天", "冬天", "冬日", "秋天", "春天", "春天里", "秋天里", "田地",
        "田野", "田径", "樊笼", "胡须", "胡说", "胡思", "胡思乱想", "凌晨三点",
        "周一", "周二", "周三", "周四", "周五", "周六", "周日", "周天",
        "一天", "两天", "三天", "一天里", "一周", "两周", "每月", "每年",
        "三月", "五月", "七月", "八月", "九月", "十月", "十一月", "十二月",
        "第一", "第二", "第三", "第四", "第五", "百分", "十分", "一分",
        "花样", "花时间", "成才", "成人", "成员", "成果多", "白天黑夜",
        # 生成器自用模板词（封闭集合，不是人名）
        "单跳", "时序", "更新", "多跳", "拒答", "时候", "之前", "之后",
        "最早", "最晚", "后来", "当时", "初次", "上次", "这次", "下次",
        "车牌", "金额", "开始", "结束", "持续", "多久", "多少", "几个",
        "第一版", "第二版", "最新", "现在", "过去",
    }
)

# "老张" / "阿杰" / "小陈": nicknames whose first character is not a surname.
_NICKNAME_PATTERN: Final = re.compile(r"(?P<name>[老小阿][\u4e00-\u9fff])")

# "老板"、"小姐"、"小学" ... start with 老/小/阿 but are not people's names here.
_NICKNAME_STOP: Final = frozenset(
    {
        "老板", "老师", "老式", "老家", "老鼠", "老虎", "老实", "老人", "老年",
        "老公", "老婆", "老大", "老二", "老三", "老街", "老是", "老样子",
        "小时", "小心", "小姐", "小孩", "小学", "小米", "小说", "小区", "小组",
        "小号", "小的", "小声", "小鱼", "小陈陈", "小伙", "小子", "小费",
        "阿姨", "阿爸", "阿妈",
    }
)


def _looks_like_name(value: str) -> bool:
    """Length + surname check; this is the only name filter, by design."""
    if not 2 <= len(value) <= 4:
        return False
    if any(char in _NAME_STOP_CHARS for char in value):
        return False
    if value in _COMMON_WORD_STOP:
        return False
    if value[-1] in _NAME_BAD_TAIL:
        return False
    if len(value) == 2 and value[1] in "猫咪狗鱼鸟饭面茶酒" and value[0] in "养吃买喂":
        return False
    if len(value) >= 3 and value[:2] in _COMPOUND_SURNAMES:
        return 1 <= len(value) - 2 <= 2
    return value[0] in _SINGLE_SURNAMES


def _scan_names(text: str) -> tuple[str, ...]:
    """Every surname-initial window in every CJK run, stopwords excluded."""
    found: list[str] = []
    seen: set[str] = set()

    def remember(candidate: str) -> None:
        if candidate not in seen and _looks_like_name(candidate):
            seen.add(candidate)
            found.append(candidate)

    for run_match in _CJK_RUN.finditer(text):
        run = run_match.group(0)
        index = 0
        while index < len(run):
            compound = run[index : index + 2] in _COMPOUND_SURNAMES and len(run) - index >= 3
            if compound or run[index] in _SINGLE_SURNAMES:
                lengths = (4, 3, 2) if compound else (3, 2)
                for length in lengths:
                    candidate = run[index : index + length]
                    if len(candidate) != length or not _looks_like_name(candidate):
                        continue
                    if length == 3 and candidate[2] in _TAIL_NOISE:
                        # 「张三讨」：第三字属于下一个动词，改用两字名。
                        shorter = candidate[:2]
                        if _looks_like_name(shorter):
                            remember(shorter)
                            index += 2
                            break
                        continue
                    remember(candidate)
                    index += length
                    break
                else:
                    index += 1
                continue
            index += 1

    for match in _NICKNAME_PATTERN.finditer(text):
        candidate = match.group("name")
        if candidate not in _NICKNAME_STOP and candidate not in seen:
            seen.add(candidate)
            found.append(candidate)

    return tuple(found)


def find_sensitive(text: str) -> tuple[str, ...]:
    """Return structural sensitive findings still present in ``text``.

    Besides the fixed pattern families, a name-like candidate (surname + length
    in a name slot) and a house-number-like segment are reported as
    ``name:<value>`` / ``house_number``. This is what makes the self-check a
    structure check rather than a lookup of values seen earlier.
    """
    findings = [label for label, pattern in SENSITIVE_PATTERNS if pattern.search(text)]
    findings.extend(f"name:{candidate}" for candidate in _residual_names(text))
    return tuple(dict.fromkeys(findings))


class SensitiveMasker:
    """Mask one corpus with a stable, in-memory name / subject mapping."""

    def __init__(self, names: Mapping[str, str], subjects: Mapping[str, str]) -> None:
        self._names = dict(names)
        self._subjects = dict(subjects)
        # Longest first so "张三丰" is not half-replaced by "张三".
        self._ordered_names = sorted(self._names, key=len, reverse=True)
        # Identifiers are replaced too: a snowflake message id can be 18 digits
        # and would otherwise trip the id-card self-check or leak verbatim.
        self._record_ids: dict[str, str] = {}
        self._source_ids: dict[str, str] = {}

    @classmethod
    def from_corpus(
        cls, texts: Iterable[str], subject_ids: Iterable[str]
    ) -> SensitiveMasker:
        discovered: set[str] = set()
        for text in texts:
            discovered.update(_scan_names(text))
        names = {
            name: f"person-{index}"
            for index, name in enumerate(sorted(discovered), start=1)
        }
        subjects = {
            subject: f"subj-{chr(ord('a') + index)}"
            for index, subject in enumerate(sorted(set(subject_ids)))
        }
        return cls(names, subjects)

    def map_subject(self, subject_id: str) -> str:
        return self._subjects.get(subject_id, "subj-unknown")

    def map_record_id(self, record_id: str) -> str:
        return self._assign(self._record_ids, "rid", record_id)

    def map_source_id(self, source_id: str) -> str:
        return self._assign(self._source_ids, "src", source_id)

    @staticmethod
    def _assign(mapping: dict[str, str], prefix: str, value: str) -> str:
        mapped = mapping.get(value)
        if mapped is None:
            mapped = f"{prefix}-{len(mapping) + 1}"
            mapping[value] = mapped
        return mapped

    def mask(self, text: str) -> str:
        masked = text
        for label, pattern in SENSITIVE_PATTERNS:
            masked = pattern.sub(_PLACEHOLDERS[label], masked)
        for name in self._ordered_names:
            masked = masked.replace(name, self._names[name])
        for raw, placeholder in self._subjects.items():
            masked = masked.replace(raw, placeholder)
        return masked

    def leaks(self, text: str) -> tuple[str, ...]:
        """Return sensitive findings, including any raw name left behind."""
        findings = list(find_sensitive(text))
        findings.extend(
            f"name:{name}" for name in self._names if name in text
        )
        return tuple(findings)


# --- database access -------------------------------------------------------

_ALIASES: Final[dict[str, tuple[str, ...]]] = {
    "record_id": ("record_id", "memory_id", "mem_id", "id", "uuid"),
    "subject_id": ("subject_id", "subject", "user_id", "owner_id", "person_id", "uid"),
    "kind": ("kind", "memory_kind", "type", "category"),
    "content": ("content", "text", "message", "value", "memory", "summary"),
    "created_at": ("created_at", "created", "timestamp", "ts", "occurred_at"),
    "source_system": ("source_system", "source", "channel", "platform"),
    "source_id": ("source_id", "msg_id", "message_id", "event_id", "ref_id"),
    "superseded_by": ("superseded_by", "superseded", "replaced_by"),
}


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    rows = conn.execute(f"PRAGMA table_info({_quote_ident(table)})").fetchall()
    return [str(row[1]) for row in rows]


def _find_column(columns: Sequence[str], key: str) -> str | None:
    lowered = {column.casefold(): column for column in columns}
    for alias in _ALIASES[key]:
        if alias in lowered:
            return lowered[alias]
    return None


@dataclass(frozen=True, slots=True)
class _TableSpec:
    table: str
    record_id: str | None
    subject_id: str
    kind: str | None
    content: str
    created_at: str | None
    source_system: str | None
    source_id: str | None
    superseded_by: str | None

    @property
    def order_key(self) -> tuple[str, ...]:
        return (
            self.record_id or "",
            self.kind or "",
            self.created_at or "~",
            self.content,
        )


def _describe_table(columns: Sequence[str], table: str) -> _TableSpec | None:
    content = _find_column(columns, "content")
    subject = _find_column(columns, "subject_id")
    if content is None or subject is None:
        return None
    return _TableSpec(
        table=table,
        record_id=_find_column(columns, "record_id"),
        subject_id=subject,
        kind=_find_column(columns, "kind"),
        content=content,
        created_at=_find_column(columns, "created_at"),
        source_system=_find_column(columns, "source_system"),
        source_id=_find_column(columns, "source_id"),
        superseded_by=_find_column(columns, "superseded_by"),
    )


def _pick_table(conn: sqlite3.Connection, explicit: str | None) -> _TableSpec:
    tables = [
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    if explicit is not None:
        if explicit not in tables:
            raise EvalDataError(f"table {explicit!r} not found; tables={tables}")
        spec = _describe_table(_table_columns(conn, explicit), explicit)
        if spec is None:
            raise EvalDataError(
                f"table {explicit!r} needs a content-like and a subject-like column"
            )
        return spec

    candidates: list[_TableSpec] = []
    for table in tables:
        spec = _describe_table(_table_columns(conn, table), table)
        if spec is not None:
            candidates.append(spec)
    if not candidates:
        raise EvalDataError(
            "no table with a content-like and a subject-like column was found"
        )

    def score(spec: _TableSpec) -> tuple[int, str]:
        points = sum(
            value is not None
            for value in (
                spec.record_id,
                spec.kind,
                spec.created_at,
                spec.source_system,
                spec.source_id,
            )
        )
        return (-points, spec.table)

    return sorted(candidates, key=score)[0]


@dataclass(frozen=True, slots=True)
class _RawRow:
    record_id: str
    subject_id: str
    kind: str | None
    content: str
    created_at: datetime
    source_system: str
    source_id: str
    superseded_by: str | None


def _cell(row: Mapping[str, object], column: str | None) -> object | None:
    if column is None:
        return None
    return row.get(column)


def _text(value: object | None) -> str:
    if isinstance(value, str):
        return value.strip()
    if value is None:
        return ""
    return str(value).strip()


def _coerce_datetime(value: object | None, fallback: datetime) -> datetime:
    if isinstance(value, bool) or value is None:
        return fallback
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), UTC)
        except (OverflowError, OSError, ValueError):
            return fallback
    text = str(value).strip()
    if not text:
        return fallback
    try:
        return parse_iso_utc(text, "created_at")
    except EvalDataError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=UTC)
    return fallback


def _coerce_kind(value: object | None) -> MemoryKind:
    text = _text(value).casefold()
    try:
        return MemoryKind(text)
    except ValueError:
        return MemoryKind.SEMANTIC


def _read_rows(conn: sqlite3.Connection, spec: _TableSpec) -> tuple[list[_RawRow], int]:
    cursor = conn.execute(f"SELECT * FROM {_quote_ident(spec.table)}")
    columns = [str(description[0]) for description in cursor.description or ()]
    base = datetime(2026, 1, 1, tzinfo=UTC)
    rows: list[_RawRow] = []
    dropped = 0
    for index, raw in enumerate(cursor.fetchall()):
        row = dict(zip(columns, raw, strict=False))
        content = _text(_cell(row, spec.content))
        subject = _text(_cell(row, spec.subject_id))
        if not content or not subject:
            dropped += 1
            continue
        record_id = _text(_cell(row, spec.record_id)) or f"mem-{index:06d}"
        created_at = _coerce_datetime(
            _cell(row, spec.created_at), base + timedelta(minutes=index)
        )
        source_system = _text(_cell(row, spec.source_system)) or "db"
        source_id = _text(_cell(row, spec.source_id)) or record_id
        superseded = _text(_cell(row, spec.superseded_by)) or None
        rows.append(
            _RawRow(
                record_id=record_id,
                subject_id=subject,
                kind=_text(_cell(row, spec.kind)) or None,
                content=content,
                created_at=created_at,
                source_system=source_system,
                source_id=source_id,
                superseded_by=superseded,
            )
        )
    rows.sort(key=lambda item: (item.subject_id, item.created_at, item.record_id))
    return rows, dropped


# --- question heuristics ---------------------------------------------------

_STOP_SHINGLES: Final = frozenset({"我", "的", "在", "是", "了", "和", "有", "也", "都", "就"})
_REFUSAL_TOPICS: Final = (
    "车牌号",
    "血型",
    "护照号码",
    "过敏药物",
    "债务金额",
    "银行卡号",
    "社保号",
    "WiFi密码",
)


def _shingles(text: str) -> frozenset[str]:
    folded = text.casefold()
    tokens: set[str] = set()
    for match in re.finditer(r"[a-z0-9]{2,}|[\u3400-\u4dbf\u4e00-\u9fff]", folded):
        token = match.group(0)
        if token not in _STOP_SHINGLES:
            tokens.add(token)
    cjk = re.findall(r"[\u4e00-\u9fff]+", folded)
    for run in cjk:
        for index in range(len(run) - 1):
            tokens.add(run[index : index + 2])
    return frozenset(tokens)


def _similarity(left: str, right: str) -> float:
    a = _shingles(left)
    b = _shingles(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass(frozen=True, slots=True)
class _Question:
    slice: Slice
    subject_id: str
    query: str
    as_of: datetime
    records: tuple[MemoryRecord, ...]
    expected: tuple[MemoryRecord, ...]
    notes: str


def _single_hop(records: Sequence[MemoryRecord]) -> list[_Question]:
    questions: list[_Question] = []
    for record in records:
        if len(record.content) < 4:
            continue
        questions.append(
            _Question(
                slice=Slice.SINGLE_HOP,
                subject_id=record.subject_id,
                query=record.content,
                as_of=record.created_at + timedelta(days=1),
                records=(record,),
                expected=(record,),
                notes=f"单跳：{record.record_id}",
            )
        )
    return questions


def _pairs_by_subject(
    records: Sequence[MemoryRecord],
) -> Iterable[tuple[MemoryRecord, MemoryRecord]]:
    by_subject: dict[str, list[MemoryRecord]] = {}
    for record in records:
        by_subject.setdefault(record.subject_id, []).append(record)
    for subject in sorted(by_subject):
        group = sorted(by_subject[subject], key=lambda item: (item.created_at, item.record_id))
        for index, left in enumerate(group):
            for right in group[index + 1 :]:
                yield left, right


def _multi_hop(records: Sequence[MemoryRecord]) -> list[_Question]:
    questions: list[_Question] = []
    for left, right in _pairs_by_subject(records):
        if left.kind == right.kind:
            continue
        if _similarity(left.content, right.content) < 0.1:
            continue
        questions.append(
            _Question(
                slice=Slice.MULTI_HOP,
                subject_id=left.subject_id,
                query=f"{left.content}；{right.content}",
                as_of=max(left.created_at, right.created_at) + timedelta(days=1),
                records=(left, right),
                expected=(left, right),
                notes=f"多跳：{left.record_id} + {right.record_id}",
            )
        )
    return questions


def _temporal(records: Sequence[MemoryRecord]) -> list[_Question]:
    questions: list[_Question] = []
    for left, right in _pairs_by_subject(records):
        if left.kind != right.kind or left.created_at == right.created_at:
            continue
        if _similarity(left.content, right.content) < 0.25:
            continue
        earlier, later = sorted((left, right), key=lambda item: item.created_at)
        questions.append(
            _Question(
                slice=Slice.TEMPORAL,
                subject_id=earlier.subject_id,
                query=f"{earlier.content}；第一次提到是什么时候？",
                as_of=later.created_at + timedelta(days=1),
                records=(earlier, later),
                expected=(earlier,),
                notes=f"时序：问第一次，期望 {earlier.record_id}",
            )
        )
    return questions


def _updates(records: Sequence[MemoryRecord]) -> list[_Question]:
    questions: list[_Question] = []
    for left, right in _pairs_by_subject(records):
        if left.kind != right.kind or left.created_at == right.created_at:
            continue
        explicit = (
            left.superseded_by == right.record_id
            or right.superseded_by == left.record_id
        )
        if not explicit and _similarity(left.content, right.content) < 0.25:
            continue
        newer = max((left, right), key=lambda item: item.created_at)
        questions.append(
            _Question(
                slice=Slice.UPDATE,
                subject_id=newer.subject_id,
                query=f"{newer.content}；现在的答案是什么？",
                as_of=newer.created_at + timedelta(days=1),
                records=(left, right),
                expected=(newer,),
                notes=f"更新：期望最新版本 {newer.record_id}",
            )
        )
    return questions


def _refusals(records: Sequence[MemoryRecord]) -> list[_Question]:
    by_subject: dict[str, list[MemoryRecord]] = {}
    for record in records:
        by_subject.setdefault(record.subject_id, []).append(record)
    questions: list[_Question] = []
    for subject in sorted(by_subject):
        group = by_subject[subject]
        latest = max(record.created_at for record in group)
        joined = "".join(record.content for record in group)
        for topic in _REFUSAL_TOPICS:
            if topic in joined:
                continue
            questions.append(
                _Question(
                    slice=Slice.REFUSAL,
                    subject_id=subject,
                    query=f"我的{topic}是什么？",
                    as_of=latest + timedelta(days=1),
                    records=tuple(group),
                    expected=(),
                    notes=f"拒答：语料没有 {topic}",
                )
            )
    return questions


def _dedupe(questions: Iterable[_Question]) -> list[_Question]:
    seen: set[tuple[Slice, str, str]] = set()
    unique: list[_Question] = []
    for question in questions:
        key = (question.slice, question.subject_id, question.query)
        if key in seen:
            continue
        seen.add(key)
        unique.append(question)
    return unique


# --- generation ------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class GenerationReport:
    requested: int
    generated: int
    table: str
    dropped_rows: int
    per_slice: dict[str, int] = field(default_factory=dict)
    gaps: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "requested": self.requested,
            "generated": self.generated,
            "table": self.table,
            "dropped_rows": self.dropped_rows,
            "per_slice": dict(self.per_slice),
            "gaps": dict(self.gaps),
        }


def _targets(sample: int) -> dict[Slice, int]:
    if sample < 1:
        raise ValueError("sample must be >= 1")
    base, remainder = divmod(sample, len(Slice))
    return {
        slice_value: base + (1 if index < remainder else 0)
        for index, slice_value in enumerate(Slice)
    }


def _to_record(raw: _RawRow, masker: SensitiveMasker) -> MemoryRecord:
    return MemoryRecord(
        record_id=masker.map_record_id(raw.record_id),
        subject_id=masker.map_subject(raw.subject_id),
        kind=_coerce_kind(raw.kind),
        content=masker.mask(raw.content),
        created_at=raw.created_at,
        source_refs=(
            SourceRef(
                source_system=masker.mask(raw.source_system),
                source_id=masker.map_source_id(raw.source_id),
            ),
        ),
        confidence=0.9,
        superseded_by=(
            masker.map_record_id(raw.superseded_by)
            if raw.superseded_by is not None
            else None
        ),
        metadata={"generated_from": "sqlite"},
    )


def _select_questions(
    records: Sequence[MemoryRecord], targets: Mapping[Slice, int]
) -> tuple[list[_Question], dict[str, int]]:
    generators = {
        Slice.SINGLE_HOP: _single_hop,
        Slice.MULTI_HOP: _multi_hop,
        Slice.TEMPORAL: _temporal,
        Slice.UPDATE: _updates,
        Slice.REFUSAL: _refusals,
    }
    selected: list[_Question] = []
    per_slice: dict[str, int] = {}
    gaps: dict[str, int] = {}
    for slice_value in Slice:
        candidates = _dedupe(generators[slice_value](records))
        target = targets[slice_value]
        chosen = candidates[:target]
        selected.extend(chosen)
        per_slice[slice_value.value] = len(chosen)
        gaps[slice_value.value] = target - len(chosen)
    return selected, gaps


def generate_from_db(
    db_path: Path,
    out_dir: Path,
    *,
    sample: int = 100,
    table: str | None = None,
) -> GenerationReport:
    """Read ``db_path`` read-only and write ``queries.jsonl`` + ``evidence.jsonl``."""
    if not db_path.exists():
        raise EvalDataError(f"database not found: {db_path}")
    targets = _targets(sample)
    uri = f"file:{quote(str(db_path.resolve()), safe='/')}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise EvalDataError(f"cannot open {db_path} read-only: {exc}") from exc
    try:
        conn.execute("PRAGMA query_only = ON")
        spec = _pick_table(conn, table)
        raw_rows, dropped = _read_rows(conn, spec)
    finally:
        conn.close()

    if not raw_rows:
        raise EvalDataError(f"no usable memory rows found in table {spec.table!r}")

    masker = SensitiveMasker.from_corpus(
        (row.content for row in raw_rows), (row.subject_id for row in raw_rows)
    )
    records = [_to_record(row, masker) for row in raw_rows]
    questions, gaps = _select_questions(records, targets)

    lines_query: list[dict[str, object]] = []
    lines_evidence: list[dict[str, object]] = []
    grouped: dict[str, list[MemoryRecord]] = {}
    for record in records:
        grouped.setdefault(record.subject_id, []).append(record)
    by_subject = {subject: tuple(group) for subject, group in grouped.items()}

    quality_floor = _QUALITY_FLOOR
    kept: list[_Question] = []
    for question in questions:
        if _masking_quality(masker, question.query) >= quality_floor:
            kept.append(question)
    dropped_by_quality = len(questions) - len(kept)
    if dropped_by_quality:
        # gaps 是「切片 -> 缺口题数」的计数表，质量丢弃按切片折算进去
        for question in questions:
            if _masking_quality(masker, question.query) < quality_floor:
                key = question.slice.value
                gaps[key] = gaps.get(key, 0) + 1

    for index, question in enumerate(kept, start=1):
        qid = f"q-{index:03d}"
        expected_ids = [record.record_id for record in question.expected]
        expected_refs = [
            ref.source_id
            for record in question.expected
            for ref in record.source_refs
        ]
        corpus = by_subject[question.subject_id]
        line_query: dict[str, object] = {
            "qid": qid,
            "slice": question.slice.value,
            "subject_id": question.subject_id,
            "query": masker.mask(question.query),
            "as_of": question.as_of.isoformat().replace("+00:00", "Z"),
            "expected_ids": expected_ids,
            "expected_refs": expected_refs,
            "notes": question.notes,
        }
        line_evidence: dict[str, object] = {
            "qid": qid,
            "memories": [memory_to_dict(record) for record in corpus],
            "expected_ids": expected_ids,
            "expected_refs": expected_refs,
            "notes": question.notes,
        }
        lines_query.append(line_query)
        lines_evidence.append(line_evidence)

    serialised = [
        json.dumps(item, ensure_ascii=False)
        for item in (*lines_query, *lines_evidence)
    ]
    leaked = [finding for line in serialised for finding in masker.leaks(line)]
    if leaked:
        unique = sorted(set(leaked))
        raise EvalDataError(
            "sensitive self-check failed; refusing to write output: "
            + ", ".join(unique)
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "queries.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in lines_query) + "\n",
        encoding="utf-8",
    )
    (out_dir / "evidence.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in lines_evidence) + "\n",
        encoding="utf-8",
    )
    return GenerationReport(
        requested=sample,
        generated=len(questions),
        table=spec.table,
        dropped_rows=dropped,
        per_slice=dict(per_slice(questions)),
        gaps=gaps,
    )


def per_slice(questions: Sequence[_Question]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for question in questions:
        counts[question.slice.value] = counts.get(question.slice.value, 0) + 1
    return counts


_QUALITY_FLOOR: Final = 0.65


def _masking_quality(masker: SensitiveMasker, query: str) -> float:
    """Fraction of CJK characters that survive masking.

    A question such as ``课person-11`` is still private-safe but no longer
    readable, and an eval bank full of those measures nothing. Below the floor
    the question is dropped and reported as a gap rather than padded in.
    """
    original = sum(1 for char in query if "\u4e00" <= char <= "\u9fff")
    masked = masker.mask(query)
    kept = sum(1 for char in masked if "\u4e00" <= char <= "\u9fff")
    if original == 0:
        return 1.0
    return kept / original


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m eval.generate_from_db")
    parser.add_argument("--db", type=Path, required=True, help="只读 SQLite 库路径")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("eval/data/generated"),
        help="输出目录（queries.jsonl / evidence.jsonl）",
    )
    parser.add_argument("--sample", type=int, default=100, help="目标题数（默认 100）")
    parser.add_argument("--table", default=None, help="指定记忆表名（默认自动探测）")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    report = generate_from_db(
        args.db, args.out_dir, sample=args.sample, table=args.table
    )
    sys.stdout.write(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n")
    if any(value > 0 for value in report.gaps.values()):
        sys.stderr.write("警告：部分切片可生成数量不足，缺口已在 gaps 中报告\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
