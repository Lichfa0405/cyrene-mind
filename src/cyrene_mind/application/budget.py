"""Deterministic character budget for the injection block.

The legacy injector filled a 3500-character budget by "taking whatever fits":
it measured ``注入块 2246/3500 字符，剩余预算 1270`` and, when a section overflowed,
dropped the whole section. The result was the wrong kind of loss — paths, ports,
error codes and commit hashes were the first things to disappear, because they
are the shortest strings in the text, while the long polite filler survived.

This module replaces "fit whatever you can" with a fixed decision order:

1. **Pinned blocks first.** A block the caller marks ``pinned`` is placed before
   anything else, so a budget squeeze cannot silently drop the identity /
   task-state sections. Pinned is a *preference*, not a guarantee: the hard cap
   ``max_chars`` still wins, and a pinned block that cannot be placed is
   reported as sacrificed (highest priority pinned blocks are served first).
2. **Then by priority**, 0-100, higher first, ties broken by input order.
3. **Only then trimming.** A block that does not fit whole is trimmed *inside*
   the block instead of being decapitated at a section boundary:
   drop low-value sentences first (no digits, no entity, pure filler), then
   truncate the trailing sentences, and finally cut the leftover sentence at a
   character position that is not inside a protected token.

"Protected token" is the audit point of the whole module: a path (``/a/b``,
``C:\\x``), an endpoint (``127.0.0.1:6185``), a version or decimal (``4.30.2``,
``0.461``) and an identifier or short hash (``CVE-2021-44228``, ``S2-05b``,
``e4f64a0``) are never cut in half. Half a path is worse than no path: it looks
like a valid path and sends the reader to the wrong place.

The module is pure: no I/O, no clock, no configuration lookup, no logging of the
content it trims. ``fit`` is deterministic (same blocks + same ``max_chars`` ->
same output) and idempotent (re-fitting its own output never shrinks it), so a
caller can re-run the budget on every request without drift.

Rendering (kept trivial so the character count is auditable):

    [section]
    text

    [other section]
    text

One block per chunk, ``"[{section}]\\n"`` header, chunks joined by a blank line.
``split_rendered`` is the inverse; it exists so the idempotency contract can be
tested (and so a caller may re-budget a rendered block).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

__all__ = [
    "DEFAULT_PRIORITY",
    "MAX_PRIORITY",
    "MIN_PRIORITY",
    "SEPARATOR",
    "TOKEN_KINDS",
    "Block",
    "TokenSpan",
    "Trimmed",
    "fit",
    "is_low_value",
    "preserved_tokens",
    "render",
    "split_rendered",
    "split_sentences",
    "token_spans",
]

MIN_PRIORITY = 0
MAX_PRIORITY = 100
DEFAULT_PRIORITY = 50
"""Priority used when the caller has no opinion (and by ``split_rendered``)."""

SEPARATOR = "\n\n"
"""Rendered blocks are separated by one blank line; it is charged to the budget."""

# --- tokens that must survive trimming ------------------------------------
#
# Each pattern is a separate entry, not one alternation, so a failing case can
# be traced to a named kind. Order is irrelevant for correctness (overlaps are
# resolved longest-first below) but is kept readable: whole-URL before path,
# endpoint before version, because the longer match must win.

TOKEN_KINDS: Mapping[str, str] = {
    # https://gitee.com/lcf-ego/Cyrene-Mind/pulls — a URL is a path plus a
    # scheme; if it is not one token, the path pattern cannot see it and a
    # character cut would land in the middle of the host name.
    "url": r"https?://[^\s<>\"'，。；、！？）】》]+",
    # C:\Users\cyrene\app.log
    "windows_path": r"(?<![\w\\])[A-Za-z]:\\(?:[\w.+-]+\\)*[\w.+-]+",
    # /srv/cyrene/data/app.db, /etc — a bare "/10" (as in "8/10") is not a path,
    # so a single-segment match must contain a letter.
    "path": (
        r"(?<![\w/:.\-\\])"
        r"(?:/(?:[\w.+-]+/)+[\w.+-]+|/[\w.+-]*[A-Za-z][\w.+-]*)"
    ),
    # src/cyrene_mind/application/budget.py, docs/deliveries/S3-04-交付说明.md,
    # ./scripts/run.sh. Two plain segments without an extension ("and/or") stay
    # untokenised: a slash is not a path on its own.
    "relative_path": (
        r"(?<![\w./\\-])"
        r"(?:\.{1,2}/[\w.+-]+(?:/[\w.+-]+)*"
        r"|(?:[\w.+-]+/){2,}[\w.+-]+"
        r"|[\w.+-]+/[\w.+-]+\.[A-Za-z0-9]{1,8})"
    ),
    # 127.0.0.1:6185, localhost:8080, cyrene.internal:5550
    "endpoint": (
        r"(?<![\w.])"
        r"(?:(?:\d{1,3}\.){3}\d{1,3}|localhost|0\.0\.0\.0|[A-Za-z][A-Za-z0-9\-]*)"
        r":\d{2,5}(?!\d)"
    ),
    # 4.30.2, 0.461, v2.1.2
    "version": r"(?<![\w.])[vV]?\d+(?:\.\d+)+(?:[-+][A-Za-z0-9.]+)*(?![\w.])",
    # CVE-2021-44228, S2-05b, S3-04 (must carry a digit, filtered in code so a
    # hyphenated English word like "self-contained" is not treated as an id)
    "identifier": r"(?<![\w\-])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+(?![\w\-])",
    # e4f64a0, c64da90, f371e02cdfc20b13b54cae7ddad0cc676b59faf3
    "hash": r"(?<!\w)[0-9a-f]{7,40}(?!\w)",
}

_COMPILED_TOKENS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(pattern)) for kind, pattern in TOKEN_KINDS.items()
)

# A hyphenated identifier only counts when it carries a digit; otherwise
# "self-contained" / "read-only" would be frozen in place and untrimmable.
_IDENTIFIER_MAX_HYPHENS = 8

_WORD_RUN_RE = re.compile(r"[A-Za-z0-9_]+")
"""Interior positions of an ASCII word run are never valid cut positions.

``_`` belongs to the run on purpose: ``tool_call_budget`` must not be delivered
as ``tool_``, which reads like a complete identifier and is worse than nothing.
"""

_SENTENCE_TERMINATORS = "。！？!?；;"
_SENTENCE_CLOSERS = "”’」』）)】》\"'"
_DANGLING_TAIL = "，,、；;：: \t　"

_MIN_SENTENCES = 1
"""Trimming never leaves a block with zero sentences; it drops the block instead."""


# --- data model ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Block:
    """One named chunk of the injection block, before budgeting.

    ``priority`` is 0-100 (higher is more important). ``pinned`` marks a block
    that must be placed before any unpinned block, regardless of priority —
    identity, active-task and hard-rule sections are the intended users.
    """

    section: str
    text: str
    priority: int = DEFAULT_PRIORITY
    pinned: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise ValueError(f"priority must be an int in [{MIN_PRIORITY}, {MAX_PRIORITY}]")
        if not MIN_PRIORITY <= self.priority <= MAX_PRIORITY:
            raise ValueError(
                f"priority {self.priority} outside [{MIN_PRIORITY}, {MAX_PRIORITY}]"
            )
        if not isinstance(self.pinned, bool):
            raise ValueError("pinned must be a bool")


@dataclass(frozen=True, slots=True)
class TokenSpan:
    """A protected token found in a text, with its character range."""

    kind: str
    text: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Trimmed:
    """Report of one budgeting pass.

    ``dropped_blocks`` / ``trimmed_blocks`` carry section names in *input order*
    so the report reads like the caller's own layout. A section name is the
    stable identifier here: block text is exactly what changed, and reporting
    the pre-trim text would keep garbage alive in the caller's memory.
    """

    text: str
    used_chars: int
    total_chars_before: int
    dropped_blocks: tuple[str, ...] = ()
    trimmed_blocks: tuple[str, ...] = ()
    preserved_tokens: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.used_chars != len(self.text):
            raise ValueError(
                f"used_chars {self.used_chars} does not match len(text) {len(self.text)}"
            )


# --- token detection -------------------------------------------------------


def _is_identifier(text: str) -> bool:
    """True when a hyphenated candidate is an id (``S2-05b``), not a word."""
    if "-" not in text:
        return False
    if text.count("-") > _IDENTIFIER_MAX_HYPHENS:
        return False
    return any(char.isdigit() for char in text)


def token_spans(text: str) -> tuple[TokenSpan, ...]:
    """Return non-overlapping protected tokens of ``text``, ordered by position.

    Overlaps are resolved longest-first, then earliest-first, so
    ``127.0.0.1:6185`` reports one ``endpoint`` rather than an ``endpoint`` plus
    a nested ``version``.
    """
    candidates: list[TokenSpan] = []
    for kind, pattern in _COMPILED_TOKENS:
        for match in pattern.finditer(text):
            value = match.group()
            if kind == "identifier" and not _is_identifier(value):
                continue
            candidates.append(
                TokenSpan(kind=kind, text=value, start=match.start(), end=match.end())
            )

    candidates.sort(key=lambda span: (span.start, -(span.end - span.start)))
    chosen: list[TokenSpan] = []
    cursor = 0
    for span in candidates:
        if span.start < cursor:
            continue
        chosen.append(span)
        cursor = span.end
    return tuple(chosen)


def preserved_tokens(text: str) -> tuple[str, ...]:
    """Return the distinct protected tokens of ``text`` in first-appearance order."""
    seen: dict[str, None] = {}
    for span in token_spans(text):
        seen.setdefault(span.text, None)
    return tuple(seen)


# --- sentences -------------------------------------------------------------


def split_sentences(text: str) -> list[str]:
    """Split ``text`` into sentences, keeping every character.

    ``"".join(split_sentences(text)) == text`` always holds, so sentence
    dropping never silently rewrites the text. Boundaries: CJK/ASCII
    ``。！？!?；;``, a newline, and an ASCII ``.`` that is preceded by a letter
    and followed by whitespace. The ASCII-dot rule is deliberately narrow:
    ``4.30.2``, ``/a/b.py`` and ``e.g.x`` must not be split, because a split
    there would expose a token to a character-level cut.
    """
    sentences: list[str] = []
    start = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        boundary = False
        if char == "\n":
            boundary = True
        elif char in _SENTENCE_TERMINATORS:
            boundary = True
            cursor = index + 1
            while cursor < length and text[cursor] in _SENTENCE_CLOSERS:
                cursor += 1
            index = cursor - 1
        elif (
            char == "."
            and 0 < index < length - 1
            and text[index - 1].isalpha()
            and text[index + 1].isspace()
        ):
            boundary = True
        if boundary:
            sentences.append(text[start : index + 1])
            start = index + 1
        index += 1
    if start < length:
        sentences.append(text[start:])
    return sentences


def is_low_value(sentence: str) -> bool:
    """True for a sentence worth dropping first.

    Low value means *all* of: no digit, no protected token, no quoted span, no
    ASCII word of two or more characters. Those are the four machine-checkable
    signals this module trusts; everything else is spared. A pure-CJK sentence
    that carries a fact but no number (``用户叫林晚照。``) is therefore
    classified as filler — see the module notes in ``docs/deliveries``: reliable
    Chinese proper-noun detection needs a model, and this layer stays
    model-free on purpose.
    """
    stripped = sentence.strip()
    if not stripped:
        return True
    if any(char.isdigit() for char in stripped):
        return False
    if token_spans(stripped):
        return False
    if any(mark in stripped for mark in ("`", '"', "“", "”", "「", "」")):
        return False
    return all(len(match.group()) < 2 for match in _WORD_RUN_RE.finditer(stripped))


# --- rendering -------------------------------------------------------------


def _render_block(block: Block, text: str) -> str:
    """Render one block; an empty body renders to nothing (no orphan header)."""
    if not text:
        return ""
    if not block.section:
        return text
    return f"[{block.section}]\n{text}"


def render(blocks: Sequence[Block]) -> str:
    """Render ``blocks`` as they would appear with unlimited budget.

    Empty blocks render to the empty string and are skipped, so they never
    contribute a stray separator (which would make ``used_chars`` drift from
    ``len(text)``).
    """
    parts = [rendered for block in blocks if (rendered := _render_block(block, block.text))]
    return SEPARATOR.join(parts)


_HEADER_RE = re.compile(r"\A\[([^\]\n]*)\]\n")


def split_rendered(text: str) -> tuple[Block, ...]:
    """Parse a rendered injection block back into blocks.

    Round-trip helper for the idempotency contract: blocks come back with
    ``priority=DEFAULT_PRIORITY`` and ``pinned=False`` because priorities are a
    placement hint, not part of the rendered text. A body that itself starts
    with ``[name]`` on the first line would be read as a header — the render
    format has no escaping, and the budget never needs one.
    """
    blocks: list[Block] = []
    for chunk in text.split(SEPARATOR):
        if not chunk:
            continue
        match = _HEADER_RE.match(chunk)
        if match is None:
            blocks.append(Block(section="", text=chunk))
        else:
            blocks.append(Block(section=match.group(1), text=chunk[match.end() :]))
    return tuple(blocks)


# --- trimming --------------------------------------------------------------


def _unbreakable(text: str) -> frozenset[int]:
    """Positions where a character-level cut is forbidden.

    A cut at ``p`` keeps ``text[:p]``. Position ``p`` is unbreakable when it
    falls strictly inside a protected token or an ASCII word run — i.e. the cut
    would deliver half a token. Boundaries equal to a span start/end are fine.
    """
    blocked: set[int] = set()
    for span in token_spans(text):
        blocked.update(range(span.start + 1, span.end))
    for match in _WORD_RUN_RE.finditer(text):
        if len(match.group()) > 1:
            blocked.update(range(match.start() + 1, match.end()))
    return frozenset(blocked)


def _tidy(candidate: str) -> str:
    """Strip trailing whitespace and a dangling list/sentence separator."""
    return candidate.rstrip().rstrip(_DANGLING_TAIL).rstrip()


def _fit_prefix(text: str, limit: int) -> str:
    """Longest token-safe prefix of ``text`` that is at most ``limit`` chars."""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    blocked = _unbreakable(text)
    for cut in range(limit, 0, -1):
        if cut in blocked:
            continue
        candidate = _tidy(text[:cut])
        if candidate:
            return candidate
    return ""


def _trim_to(text: str, limit: int) -> str:
    """Trim ``text`` to at most ``limit`` characters, in the fixed order.

    Order matters and is the point of the task: filler goes before substance,
    and a substance sentence is cut at a character boundary only when dropping
    whole sentences is not enough. Returns ``""`` when nothing fits, which the
    caller reports as a dropped block rather than an empty section.
    """
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text

    sentences = split_sentences(text)
    work = list(sentences)

    # 1 · drop low-value sentences, latest first, stopping as soon as we fit.
    for index in range(len(work) - 1, -1, -1):
        if len(work) <= _MIN_SENTENCES or len("".join(work)) <= limit:
            break
        if is_low_value(work[index]):
            del work[index]

    # 2 · drop trailing sentences (the tail is the most local, least stable).
    while len(work) > _MIN_SENTENCES and len("".join(work)) > limit:
        work.pop()

    joined = "".join(work)
    if len(joined) <= limit:
        return _tidy(joined)

    # 3 · cut inside the surviving text at a token-safe boundary.
    return _fit_prefix(joined, limit)


# --- placement -------------------------------------------------------------


def _header_len(block: Block) -> int:
    return 0 if not block.section else len(block.section) + 3  # "[" + "]" + "\n"


def fit(blocks: Sequence[Block], max_chars: int) -> Trimmed:
    """Fit ``blocks`` into at most ``max_chars`` characters.

    Placement order: pinned (priority desc, input order), then unpinned
    (priority desc, input order). Render order is always input order, so the
    injection layout does not shuffle between turns.

    Guarantees:

    * ``len(result.text) <= max_chars`` for every ``max_chars``, including 0
      and negative (clamped to 0); never raises for a tight budget.
    * ``result.used_chars == len(result.text)``.
    * No protected token is ever delivered half-cut. A block whose only content
      is a token longer than the remaining budget is dropped, not truncated.
    * Idempotent: ``fit(split_rendered(r.text), max_chars).text`` is never
      shorter than ``r.text``.
    """
    items = [block for block in blocks if block.text]
    limit = max(0, max_chars)
    total_before = len(render(items))

    if not items or limit <= 0:
        return Trimmed(
            text="",
            used_chars=0,
            total_chars_before=total_before,
            dropped_blocks=tuple(block.section for block in items),
        )

    order = sorted(
        range(len(items)),
        key=lambda index: (
            0 if items[index].pinned else 1,
            -items[index].priority,
            index,
        ),
    )

    placed: dict[int, str] = {}
    dropped: set[int] = set()
    trimmed: set[int] = set()
    used = 0

    for index in order:
        block = items[index]
        separator_cost = len(SEPARATOR) if placed else 0
        available = limit - used - separator_cost - _header_len(block)
        if available <= 0:
            dropped.add(index)
            continue
        if len(block.text) <= available:
            placed[index] = block.text
            used += separator_cost + _header_len(block) + len(block.text)
            continue
        kept = _trim_to(block.text, available)
        if not kept:
            dropped.add(index)
            continue
        placed[index] = kept
        trimmed.add(index)
        used += separator_cost + _header_len(block) + len(kept)

    text = SEPARATOR.join(
        rendered
        for index in range(len(items))
        if (rendered := _render_block(items[index], placed.get(index, "")))
    )
    # Guard, not a branch: the placement loop charges every header and separator
    # it uses, so a drift here means the hard cap could be exceeded. Failing loud
    # is the only acceptable outcome for a budget overrun.
    if len(text) != used or len(text) > limit:
        raise RuntimeError(f"budget accounting drifted: used={used} rendered={len(text)}")

    return Trimmed(
        text=text,
        used_chars=len(text),
        total_chars_before=total_before,
        dropped_blocks=tuple(items[i].section for i in range(len(items)) if i in dropped),
        trimmed_blocks=tuple(items[i].section for i in range(len(items)) if i in trimmed),
        preserved_tokens=preserved_tokens(text),
    )
