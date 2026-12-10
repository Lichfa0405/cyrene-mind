"""把派发单需要的数据导出成脱敏样本包，供外部 agent 在沙箱里干活。

为什么要这一步
--------------
外部 agent（Trae / WorkBuddy）跑在隔离沙箱里，看不到 `/root/astrbot-data/...`，
也拿不到 `/root/backup/...`。直接把原库丢过去也不合适：库内正文是未脱敏的
真实对话（脱敏只在读取层做，库内原值仍在）。所以导出这一步干两件事：

1 抽样本：只给任务需要的那部分，不给全库
2 脱敏：走与读取层同一套 `redact`，凭据类内容不进样本包

产物（默认 `/tmp/dispatch_export/`）
------------------------------------
· `l0_profile.jsonl`   L0 画像 45 条：id / kind / content / created_at / key / category
· `memories.jsonl`     memories 全量元信息 + 脱敏正文（单 C 造 query 用）
· `events_sample.jsonl` events 抽样（默认 600 条，按时间均匀抽样）
· `plugin_l0.jsonl`    插件库 l0_profile 45 条，供 provenance 断点比对
· `MANIFEST.md`        条数、sha256、脱敏替换计数、生成时间

用法
----
    python tools/export_for_dispatch.py --out /tmp/dispatch_export
    python tools/export_for_dispatch.py --events 600 --no-plugin

只读打开两个库；不写任何库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cyrene_mind.adapters.redaction import redact  # noqa: E402

CORE_DB = "/root/astrbot-data/data/cyrene_mind/core.db"
PLUGIN_DB = (
    "/root/astrbot-data/data/plugin_data/astrbot_plugin_cyrene_memory/cyrene_memory.db"
)
SUBJECT = "100000000"


def _connect(path: str) -> sqlite3.Connection:
    """Open read-only; a dispatch export must never mutate the source."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> str:
    digest = hashlib.sha256()
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            line = json.dumps(row, ensure_ascii=False) + "\n"
            handle.write(line)
            digest.update(line.encode("utf-8"))
    return digest.hexdigest()[:16]


def _meta_key(metadata_json: str) -> tuple[str, str]:
    """Pull the L0 key/category out of metadata, tolerating junk."""
    try:
        data = json.loads(metadata_json)
    except (TypeError, ValueError):
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    return str(data.get("key", "")), str(data.get("category", ""))


def export_l0(core: sqlite3.Connection) -> tuple[list[dict[str, object]], int]:
    rows: list[dict[str, object]] = []
    hits = 0
    for row in core.execute(
        "SELECT id, content, created_at, confidence, metadata_json FROM memories "
        "WHERE subject_id = ? AND kind = 'semantic' ORDER BY id",
        (SUBJECT,),
    ):
        text, stats = redact(row["content"])
        hits += sum(stats.values())
        key, category = _meta_key(row["metadata_json"])
        rows.append(
            {
                "id": row["id"],
                "key": key,
                "category": category,
                "content": text,
                "created_at": row["created_at"],
                "confidence": row["confidence"],
            }
        )
    return rows, hits


def export_memories(core: sqlite3.Connection) -> tuple[list[dict[str, object]], int]:
    rows: list[dict[str, object]] = []
    hits = 0
    for row in core.execute(
        "SELECT id, kind, content, importance, created_at, metadata_json FROM memories "
        "WHERE subject_id = ? ORDER BY created_at",
        (SUBJECT,),
    ):
        text, stats = redact(row["content"])
        hits += sum(stats.values())
        rows.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "content": text,
                "importance": row["importance"],
                "created_at": row["created_at"],
            }
        )
    return rows, hits


def export_events(
    core: sqlite3.Connection, want: int
) -> tuple[list[dict[str, object]], int]:
    """Sample events evenly across the whole span, not just the newest ones."""
    total = core.execute(
        "SELECT COUNT(*) FROM events WHERE subject_id = ?", (SUBJECT,)
    ).fetchone()[0]
    if total == 0:
        return [], 0
    step = max(1, total // want)
    rows: list[dict[str, object]] = []
    hits = 0
    for index, row in enumerate(
        core.execute(
            "SELECT id, kind, content, occurred_at, source_system FROM events "
            "WHERE subject_id = ? ORDER BY occurred_at",
            (SUBJECT,),
        )
    ):
        if index % step:
            continue
        text, stats = redact(row["content"])
        hits += sum(stats.values())
        rows.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "content": text,
                "occurred_at": row["occurred_at"],
                "source_system": row["source_system"],
            }
        )
        if len(rows) >= want:
            break
    return rows, hits


def export_plugin_l0(path: str) -> list[dict[str, object]]:
    conn = _connect(path)
    try:
        return [
            {
                "id": row["id"],
                "key": row["key"],
                "category": row["category"],
                "value": redact(row["value"] or "")[0],
            }
            for row in conn.execute(
                "SELECT id, key, category, value FROM l0_profile ORDER BY id"
            )
        ]
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出脱敏派发样本包")
    parser.add_argument("--core", default=CORE_DB)
    parser.add_argument("--plugin", default=PLUGIN_DB)
    parser.add_argument("--out", default="/tmp/dispatch_export")
    parser.add_argument("--events", type=int, default=600)
    parser.add_argument("--no-plugin", action="store_true", help="跳过插件库（对方拿不到时）")
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    core = _connect(args.core)
    try:
        l0, l0_hits = export_l0(core)
        memories, mem_hits = export_memories(core)
        events, ev_hits = export_events(core, args.events)
    finally:
        core.close()

    lines = [
        "# 派发样本包 · 生成说明",
        "",
        f"生成时间（UTC）：{datetime.now(UTC).isoformat(timespec='seconds')}",
        f"subject_id：{SUBJECT}",
        "",
        "## 内容",
        "",
        f"· `l0_profile.jsonl` —— {len(l0)} 条（L0 画像，单 A 主料）",
        f"· `memories.jsonl` —— {len(memories)} 条（含 episodic/semantic，单 C 造 query 用）",
        f"· `events_sample.jsonl` —— {len(events)} 条（按时间均匀抽样，原库更多）",
    ]

    if not args.no_plugin:
        try:
            plugin_rows = export_plugin_l0(args.plugin)
            digest = _write_jsonl(out / "plugin_l0.jsonl", plugin_rows)
            lines.append(
                f"· `plugin_l0.jsonl` —— {len(plugin_rows)} 条（插件活库 l0_profile，provenance 对账用）"
                f"，sha256[:16]={digest}"
            )
        except sqlite3.Error as exc:
            lines.append(f"· `plugin_l0.jsonl` —— 跳过（{exc}）")

    lines += [
        "",
        "## 校验",
        "",
        f"· `l0_profile.jsonl` sha256[:16] = {_write_jsonl(out / 'l0_profile.jsonl', l0)}",
        f"· `memories.jsonl` sha256[:16] = {_write_jsonl(out / 'memories.jsonl', memories)}",
        "· `events_sample.jsonl` sha256[:16] = "
        f"{_write_jsonl(out / 'events_sample.jsonl', events)}",
        "",
        "## 脱敏",
        "",
        f"· 正文替换总数：L0 {l0_hits} 处 / memories {mem_hits} 处 / events {ev_hits} 处",
        "· 走的是读取层同一套 `redact()`，凭据、密钥、令牌类内容已替换",
        "· 仍属真实对话样本：请勿外传、勿粘贴进公开渠道，用完删",
        "",
        "## 这些文件替代了什么",
        "",
        "派发单里写的 `/root/astrbot-data/data/cyrene_mind/core.db`、`/root/backup/...`",
        "在外部 agent 的沙箱里不存在。用它代替：",
        "",
        "· 单 A 用 `l0_profile.jsonl` + `plugin_l0.jsonl`",
        "· 单 C 用 `memories.jsonl` + `events_sample.jsonl`",
        "· 单 B 不需要这些，压测用脚本自造的合成库",
    ]
    (out / "MANIFEST.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
