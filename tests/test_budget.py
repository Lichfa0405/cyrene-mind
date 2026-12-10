"""Tests for the deterministic character budget (``application/budget.py``).

The suite locks the three things the dispatcher asks for and that are easy to
lose later: the hard cap (never a character over ``max_chars``), the placement
order (pinned, then priority), and the token rule (path / endpoint / version /
hash are never delivered half-cut). Trimming *policy* — filler before substance
— is asserted sentence by sentence, and the report is checked against
``len(text)`` every single time.
"""

from __future__ import annotations

import random

import pytest

from cyrene_mind.application.budget import (
    DEFAULT_PRIORITY,
    SEPARATOR,
    Block,
    TokenSpan,
    Trimmed,
    fit,
    is_low_value,
    preserved_tokens,
    render,
    split_rendered,
    split_sentences,
    token_spans,
)

FILLER = "请注意以上内容仅供参考，具体请结合实际判断。"
LOW_FILLER = "总之要多加小心，不要着急。"


def _header(section: str) -> int:
    """Characters a section header costs in the rendered block."""
    return len(section) + 3  # "[" + "]" + "\n"


def _body_budget(section: str, body: str) -> int:
    """Exact budget that fits ``body`` under ``section`` and not one char more."""
    return _header(section) + len(body)


def _block(section: str, text: str, priority: int = 50, pinned: bool = False) -> Block:
    return Block(section=section, text=text, priority=priority, pinned=pinned)


# --- token detection ------------------------------------------------------


def test_detects_unix_and_windows_paths() -> None:
    spans = token_spans("配置在 /srv/cyrene/data/app.db，备份到 C:\\Users\\cyrene\\bak")
    assert [span.text for span in spans] == [
        "/srv/cyrene/data/app.db",
        "C:\\Users\\cyrene\\bak",
    ]
    assert [span.kind for span in spans] == ["path", "windows_path"]


def test_detects_relative_paths() -> None:
    spans = token_spans("改 src/cyrene_mind/application/budget.py 与 ./scripts/run.sh")
    assert [span.text for span in spans] == [
        "src/cyrene_mind/application/budget.py",
        "./scripts/run.sh",
    ]
    assert all(span.kind == "relative_path" for span in spans)


def test_slash_alone_is_not_a_path() -> None:
    """``8/10`` and ``and/or`` must stay trimmable: a slash is not a path."""
    assert token_spans("第四层已收尾（8/10、前五 8/10）") == ()
    assert token_spans("and/or 这种写法") == ()


def test_detects_endpoints() -> None:
    spans = token_spans("监听 127.0.0.1:6185，也接受 localhost:8080 与 0.0.0.0:5550")
    assert [span.text for span in spans] == [
        "127.0.0.1:6185",
        "localhost:8080",
        "0.0.0.0:5550",
    ]
    assert all(span.kind == "endpoint" for span in spans)


def test_endpoint_beats_nested_version() -> None:
    """``127.0.0.1:6185`` is one endpoint, not an endpoint plus a version."""
    spans = token_spans("127.0.0.1:6185")
    assert len(spans) == 1
    assert spans[0].kind == "endpoint"


def test_detects_versions_and_decimals() -> None:
    spans = token_spans("升级到 4.30.2，阈值 0.461，旧版 v2.1.2")
    assert [span.text for span in spans] == ["4.30.2", "0.461", "v2.1.2"]
    assert all(span.kind == "version" for span in spans)


def test_detects_identifiers_and_short_hashes() -> None:
    spans = token_spans("CVE-2021-44228 影响 S2-05b，提交 e4f64a0 已修")
    assert [span.text for span in spans] == ["CVE-2021-44228", "S2-05b", "e4f64a0"]
    assert [span.kind for span in spans] == ["identifier", "identifier", "hash"]


def test_hyphenated_english_words_are_not_identifiers() -> None:
    """``self-contained`` has no digit, so it must stay freely trimmable."""
    assert token_spans("a self-contained note") == ()


def test_token_spans_are_ordered_and_disjoint() -> None:
    text = "见 /a/b 与 127.0.0.1:6185 以及 4.30.2 和 e4f64a0"
    spans = token_spans(text)
    assert all(left.end <= right.start for left, right in zip(spans, spans[1:], strict=False))
    assert all(text[span.start : span.end] == span.text for span in spans)
    assert isinstance(spans[0], TokenSpan)


def test_url_is_one_token() -> None:
    spans = token_spans("参考 https://gitee.com/lcf-ego/Cyrene-Mind/pulls 的说明")
    assert [span.kind for span in spans] == ["url"]


# --- sentence splitting ---------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "一句。两句！三句？",
        "带路径 /srv/a/b.py 和版本 4.30.2 的句子。下一句。",
        "一行\n二行\n\n三行",
        "English sentence. And another.",
        "没有终止符的尾巴",
    ],
)
def test_split_sentences_round_trips(text: str) -> None:
    assert "".join(split_sentences(text)) == text


def test_split_sentences_does_not_split_versions_or_paths() -> None:
    sentences = split_sentences("版本 4.30.2 已上线。路径 /a/b.py 不变。")
    assert len(sentences) == 2
    assert "4.30.2" in sentences[0]


def test_is_low_value_marks_pure_filler_only() -> None:
    assert is_low_value(FILLER) is True
    assert is_low_value(LOW_FILLER) is True
    assert is_low_value("阈值 0.461 已调低。") is False
    assert is_low_value("配置在 /srv/a/b。") is False
    assert is_low_value("提到 `inject` 开关。") is False
    assert is_low_value("run pytest first") is False


# --- placement: everything fits -------------------------------------------


def test_all_blocks_fit_when_budget_is_roomy() -> None:
    blocks = [
        _block("身份", "用户是林晚照，偏好简洁回答。", priority=90, pinned=True),
        _block("任务", "迁移 S3-04。", priority=70),
        _block("备注", "无。", priority=10),
    ]
    expected = render(blocks)
    result = fit(blocks, 3500)

    assert result.text == expected
    assert result.used_chars == len(expected) == result.total_chars_before
    assert result.dropped_blocks == ()
    assert result.trimmed_blocks == ()
    assert result.used_chars <= 3500


def test_total_chars_before_is_the_untrimmed_render() -> None:
    blocks = [_block("甲", "一二三。"), _block("乙", "四五六。")]
    result = fit(blocks, 10)
    assert result.total_chars_before == len(render(blocks))
    assert result.used_chars < result.total_chars_before


def test_empty_input_returns_empty_text() -> None:
    result = fit([], 3500)
    assert result.text == ""
    assert result.used_chars == 0
    assert result.total_chars_before == 0
    assert result.dropped_blocks == ()
    assert result.trimmed_blocks == ()
    assert result.preserved_tokens == ()


def test_empty_blocks_are_ignored_and_never_cost_a_separator() -> None:
    blocks = [_block("甲", "内容。"), _block("空", ""), _block("乙", "内容二。")]
    result = fit(blocks, 3500)
    assert result.text == "[甲]\n内容。" + SEPARATOR + "[乙]\n内容二。"
    assert result.dropped_blocks == ()


# --- placement: priority --------------------------------------------------


def test_drops_lowest_priority_blocks_first() -> None:
    keep = _block("关键", "核心库 /srv/a/b。", priority=95)
    drop = _block("闲聊", "昨天聊了很久的天气。", priority=5)
    result = fit([keep, drop], _body_budget("关键", keep.text))

    assert "核心库" in result.text
    assert "昨天" not in result.text
    assert result.dropped_blocks == ("闲聊",)
    assert result.trimmed_blocks == ()


def test_equal_priority_keeps_input_order() -> None:
    first = _block("甲", "甲内容。", priority=50)
    second = _block("乙", "乙内容。", priority=50)
    result = fit([first, second], _body_budget("甲", first.text))
    assert result.text == "[甲]\n甲内容。"
    assert result.dropped_blocks == ("乙",)


def test_render_keeps_input_order_even_when_priority_differs() -> None:
    blocks = [
        _block("低", "低优先级内容。", priority=10),
        _block("高", "高优先级内容。", priority=90),
    ]
    result = fit(blocks, 3500)
    assert result.text.index("[低]") < result.text.index("[高]")


def test_pinned_beats_higher_priority_unpinned() -> None:
    pinned = _block("身份", "用户是林晚照。", priority=1, pinned=True)
    loud = _block("细节", "无关但很重要的长段落。" * 5, priority=100)
    result = fit([loud, pinned], _body_budget("身份", pinned.text))

    assert result.text == "[身份]\n用户是林晚照。"
    assert result.dropped_blocks == ("细节",)


def test_pinned_blocks_are_sacrificed_in_priority_order() -> None:
    high = _block("高钉", "高钉内容。", priority=90, pinned=True)
    low = _block("低钉", "低钉内容。", priority=20, pinned=True)
    result = fit([low, high], _body_budget("高钉", high.text))

    assert result.text == "[高钉]\n高钉内容。"
    assert result.dropped_blocks == ("低钉",)


# --- placement: trimming --------------------------------------------------


def test_tight_budget_trims_instead_of_dropping() -> None:
    block = _block("任务", "核心库在 /srv/a/app.db。" + FILLER, priority=80)
    result = fit([block], _body_budget("任务", "核心库在 /srv/a/app.db。"))

    assert result.dropped_blocks == ()
    assert result.trimmed_blocks == ("任务",)
    assert "/srv/a/app.db" in result.text
    assert "仅供参考" not in result.text
    assert result.used_chars <= _body_budget("任务", "核心库在 /srv/a/app.db。")


def test_filler_sentences_go_before_technical_ones() -> None:
    body = FILLER + "核心库在 /srv/a/app.db。" + LOW_FILLER
    block = _block("任务", body, priority=80)
    result = fit([block], _body_budget("任务", "核心库在 /srv/a/app.db。"))

    assert "/srv/a/app.db" in result.text
    assert "仅供参考" not in result.text
    assert "不要着急" not in result.text


def test_tail_sentences_dropped_before_character_cut() -> None:
    body = "第一句是核心结论。" + "第二句补充说明。第三句更次要。"
    block = _block("段", body, priority=80)
    result = fit([block], _body_budget("段", "第一句是核心结论。" + "第二句补充说明。"))

    assert result.text == "[段]\n第一句是核心结论。第二句补充说明。"
    assert result.trimmed_blocks == ("段",)


def test_character_cut_lands_before_a_token_not_inside_it() -> None:
    """The cut may drop the whole endpoint; it may never halve it."""
    body = "查看 /srv/data/app.db 与 127.0.0.1:6185 的差异说明"
    block = _block("段", body, priority=80)
    # Budget stops three characters inside the endpoint.
    budget = _header("段") + body.index("127.0.0.1:6185") + 3
    result = fit([block], budget)

    assert "127.0.0.1:6185" not in result.text
    assert result.text.endswith("查看 /srv/data/app.db 与")
    assert len(result.text) <= budget


def test_char_truncation_never_ends_with_a_partial_word() -> None:
    body = "关键词 tool_call_budget 出现在句中"
    # Budget stops six characters inside "tool_call_budget".
    budget = _header("段") + body.index("tool_call_budget") + 6
    result = fit([_block("段", body, priority=80)], budget)

    assert result.text == "[段]\n关键词"
    assert "tool" not in result.text


# --- token preservation under trimming (one class per test) ---------------


def _trimmed_text(section: str, body: str, keep_body: str) -> str:
    """Budget just enough for ``keep_body`` while ``body`` needs trimming."""
    result = fit([_block(section, body, priority=80)], _body_budget(section, keep_body))
    assert result.trimmed_blocks == (section,)
    return result.text


def test_path_survives_trimming() -> None:
    body = FILLER + "核心库在 /srv/cyrene/data/app.db。" + LOW_FILLER
    text = _trimmed_text("任务", body, "核心库在 /srv/cyrene/data/app.db。")
    assert "/srv/cyrene/data/app.db" in text
    assert "/srv/cyrene/data/app.db" in preserved_tokens(text)


def test_windows_path_survives_trimming() -> None:
    body = FILLER + "备份目录 C:\\Users\\cyrene\\bak。" + LOW_FILLER
    text = _trimmed_text("任务", body, "备份目录 C:\\Users\\cyrene\\bak。")
    assert "C:\\Users\\cyrene\\bak" in text


def test_endpoint_survives_trimming() -> None:
    body = FILLER + "面板在 127.0.0.1:6185。" + LOW_FILLER
    text = _trimmed_text("任务", body, "面板在 127.0.0.1:6185。")
    assert "127.0.0.1:6185" in text


def test_version_survives_trimming() -> None:
    body = FILLER + "线上版本 4.30.2。" + LOW_FILLER
    text = _trimmed_text("任务", body, "线上版本 4.30.2。")
    assert "4.30.2" in text


def test_decimal_survives_trimming() -> None:
    body = FILLER + "阈值调到 0.461。" + LOW_FILLER
    text = _trimmed_text("任务", body, "阈值调到 0.461。")
    assert "0.461" in text


def test_cve_survives_trimming() -> None:
    body = FILLER + "漏洞 CVE-2021-44228 需升级。" + LOW_FILLER
    text = _trimmed_text("任务", body, "漏洞 CVE-2021-44228 需升级。")
    assert "CVE-2021-44228" in text


def test_task_id_survives_trimming() -> None:
    body = FILLER + "本单是 S2-05b。" + LOW_FILLER
    text = _trimmed_text("任务", body, "本单是 S2-05b。")
    assert "S2-05b" in text


def test_short_hash_survives_trimming() -> None:
    body = FILLER + "基线提交 e4f64a0。" + LOW_FILLER
    text = _trimmed_text("任务", body, "基线提交 e4f64a0。")
    assert "e4f64a0" in text


# --- report ---------------------------------------------------------------


def test_preserved_tokens_lists_output_tokens_only() -> None:
    kept = _block("甲", "路径 /srv/a/b 与端口 127.0.0.1:6185。", priority=90)
    dropped = _block("乙", "版本 4.30.2 与提交 e4f64a0。", priority=5)
    result = fit([kept, dropped], _body_budget("甲", kept.text))

    assert result.preserved_tokens == ("/srv/a/b", "127.0.0.1:6185")
    assert "4.30.2" not in result.preserved_tokens


def test_preserved_tokens_are_deduplicated() -> None:
    block = _block("甲", "用 /srv/a/b，再用 /srv/a/b。", priority=90)
    result = fit([block], 3500)
    assert result.preserved_tokens == ("/srv/a/b",)


def test_used_chars_always_matches_text_length() -> None:
    blocks = [
        _block("甲", "核心库 /srv/a/app.db。" + FILLER, priority=90, pinned=True),
        _block("乙", "版本 4.30.2，端口 127.0.0.1:6185。" + LOW_FILLER, priority=60),
        _block("丙", FILLER, priority=20),
    ]
    for max_chars in (0, 1, 5, 12, 30, 60, 90, 140, 400, 3500):
        result = fit(blocks, max_chars)
        assert result.used_chars == len(result.text)
        assert result.used_chars <= max_chars


# --- hard cap and degenerate budgets --------------------------------------


@pytest.mark.parametrize("max_chars", list(range(0, 60)))
def test_extreme_budgets_never_raise_and_never_overflow(max_chars: int) -> None:
    blocks = [
        _block("甲", "核心库 /srv/a/app.db，端口 127.0.0.1:6185。" + FILLER, priority=90),
        _block("乙", "版本 4.30.2。" + LOW_FILLER, priority=40),
    ]
    result = fit(blocks, max_chars)
    assert len(result.text) <= max_chars
    assert result.used_chars == len(result.text)


def test_zero_budget_drops_everything() -> None:
    result = fit([_block("甲", "内容。")], 0)
    assert result.text == ""
    assert result.dropped_blocks == ("甲",)


def test_negative_budget_is_clamped_to_zero() -> None:
    result = fit([_block("甲", "内容。")], -50)
    assert result.text == ""


def test_budget_below_header_costs_drops_the_block() -> None:
    result = fit([_block("很长的段名", "内容。")], 3)
    assert result.text == ""
    assert result.dropped_blocks == ("很长的段名",)


def test_token_longer_than_budget_drops_the_block_instead_of_cutting() -> None:
    body = "/very/long/path/that/exceeds/the/budget/app.db"
    result = fit([_block("段", body)], 10)
    assert result.text == ""
    assert result.dropped_blocks == ("段",)


# --- idempotency and purity -----------------------------------------------


def test_fit_is_idempotent_on_its_own_output() -> None:
    blocks = [
        _block("身份", "用户是林晚照，偏好简洁。" + FILLER, priority=90, pinned=True),
        _block("任务", "核心库在 /srv/a/app.db，端口 127.0.0.1:6185。" + LOW_FILLER, priority=70),
        _block("备注", FILLER, priority=10),
    ]
    for max_chars in (30, 60, 90, 150, 400, 3500):
        once = fit(blocks, max_chars)
        twice = fit(split_rendered(once.text), max_chars)
        assert len(twice.text) >= len(once.text)
        assert twice.text == once.text


def test_fit_is_pure_and_repeatable() -> None:
    blocks = [_block("段", "核心库 /srv/a。", priority=30)]
    assert fit(blocks, 200) == fit(blocks, 200)


def test_random_budgets_hold_the_hard_cap() -> None:
    rng = random.Random(20261204)
    corpus = [
        "核心库 /srv/cyrene/data/app.db 已迁移。",
        "端口 127.0.0.1:6185 监听正常。",
        "版本 4.30.2 与 v2.1.2 并存。",
        FILLER,
        "提交 e4f64a0 修复 CVE-2021-44228。",
        "本单 S2-05b 已合入。",
    ]
    for _ in range(60):
        blocks = [
            _block(
                f"段{index}",
                "".join(rng.choice(corpus) for _ in range(rng.randint(1, 3))),
                priority=rng.randint(0, 100),
                pinned=rng.random() < 0.3,
            )
            for index in range(rng.randint(1, 5))
        ]
        max_chars = rng.randint(0, 260)
        result = fit(blocks, max_chars)
        assert len(result.text) <= max_chars
        assert result.used_chars == len(result.text)
        again = fit(split_rendered(result.text), max_chars)
        assert len(again.text) >= len(result.text)


# --- contracts ------------------------------------------------------------


@pytest.mark.parametrize("priority", [-1, 101, 1000])
def test_block_rejects_priority_out_of_range(priority: int) -> None:
    with pytest.raises(ValueError, match="priority"):
        Block(section="段", text="内容", priority=priority)


def test_block_rejects_non_int_priority() -> None:
    with pytest.raises(ValueError, match="priority"):
        Block(section="段", text="内容", priority=True)  # type: ignore[arg-type]


def test_block_defaults_are_documented_values() -> None:
    block = Block(section="段", text="内容")
    assert block.priority == DEFAULT_PRIORITY
    assert block.pinned is False


def test_trimmed_rejects_inconsistent_used_chars() -> None:
    with pytest.raises(ValueError, match="used_chars"):
        Trimmed(text="abc", used_chars=2, total_chars_before=10)


def test_split_rendered_round_trips_sections() -> None:
    blocks = [_block("甲", "内容一。"), _block("乙", "内容二。")]
    parsed = split_rendered(render(blocks))
    assert [block.section for block in parsed] == ["甲", "乙"]
    assert [block.text for block in parsed] == ["内容一。", "内容二。"]
