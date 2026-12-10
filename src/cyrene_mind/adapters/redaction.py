"""读取层脱敏：事件 payload 出库前遮蔽凭据与身份号。

为什么需要这一层
----------------
旧插件把工具调用参数原样写进 ``event_stream``。2026-12-04 迁移 4929 条进
Core 后实测：payload 里带着 20 处面板 API key、11 处 ``sk-`` 模型密钥、
1 处 GitHub 令牌、若干 Bearer 头和学号。

写入侧不改历史（保真、可回溯），风险从**读取侧**收口：默认出库即遮蔽，
原始值留在库里，需要查证时走显式的 ``reveal`` 路径并留痕。

设计取舍
--------
* 只遮蔽「长得像凭据/身份号」的串，不做通用 PII 识别——过度遮蔽会毁掉
  溯源价值，而溯源正是 events 表存在的理由；
* 遮蔽是**幂等**的：已遮蔽过的文本再跑一遍不变，所以可以在任意读取层
  重复调用；
* 不打印、不记录原始值：遮蔽函数只返回替换后的文本与命中计数。
"""

from __future__ import annotations

import re
from typing import Final

# 每一对：名称、正则、替换占位符。
# 顺序有意义：先吃掉整段 Bearer，避免里面的 token 被后续规则二次切碎。
REDACTION_RULES: Final[tuple[tuple[str, re.Pattern[str], str], ...]] = (
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}"), "Bearer <REDACTED>"),
    ("panel_key", re.compile(r"abk_[A-Za-z0-9_\-]{8,}"), "abk_<REDACTED>"),
    ("openai_key", re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-<REDACTED>"),
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}"), "gh<TYPE>_<REDACTED>"),
    ("anthropic_key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"), "sk-ant-<REDACTED>"),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
     "<JWT-REDACTED>"),
    # 学号 8-12 位纯数字；用前后边界避免吃掉时间戳与端口
    ("student_id", re.compile(r"(?<![\dA-Za-z])20\d{8}(?![\dA-Za-z])"), "<STUDENT_ID>"),
)


def redact(text: str) -> tuple[str, dict[str, int]]:
    """Return ``(masked_text, hit_counts)``. Idempotent, never logs raw values."""
    masked = text
    counts: dict[str, int] = {}
    for name, pattern, placeholder in REDACTION_RULES:
        masked, hits = pattern.subn(placeholder, masked)
        if hits:
            counts[name] = counts.get(name, 0) + hits
    return masked, counts


def redact_payload(payload: dict[str, object]) -> dict[str, object]:
    """Redact every string in a one-level payload, leaving structure intact.

    事件 payload 的形态是 ``{"content": ..., "role": ...}`` 这类扁平字典，
    深层递归会把时间和数字一起改掉，得不偿失。
    """
    cleaned: dict[str, object] = {}
    for key, value in payload.items():
        if isinstance(value, str):
            cleaned[key] = redact(value)[0]
        else:
            cleaned[key] = value
    return cleaned


def has_credentials(text: str) -> bool:
    """Cheap pre-check used by report tooling (no masking, no side effects)."""
    return any(pattern.search(text) for _, pattern, _ in REDACTION_RULES)
