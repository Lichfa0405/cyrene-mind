#!/usr/bin/env python3
"""只读 SQLite 盘点脚本（S3-10）。

红线：
1. 绝不直接连接源库执行任何语句（包括 PRAGMA）；
2. 先把源库（连同 -wal / -shm）复制到临时目录，再以 mode=ro 打开副本；
3. 复制前后各取一次 (size, mtime, sha256)，用于判断源库在复制期间是否变化。

用法：
    python3 tools/inventory_readonly.py --db /path/to/source.db
    python3 tools/inventory_readonly.py --db ... --json-out /tmp/inv.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time

MAX_CONTENT_LEN = 8000          # 「超长内容」阈值（字符）
TIME_FUTURE_TOLERANCE = 86400   # 允许的未来偏移（秒）
MIN_SANE_TS = 946684800         # 2000-01-01，早于此视为时间异常

CONTENT_COLUMNS = ("content", "text", "value", "summary")
TIME_COLUMNS = ("created_at", "updated_at", "event_time", "first_seen", "last_seen")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(path: str) -> dict:
    st = os.stat(path)
    return {
        "path": path,
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "sha256": sha256_file(path),
    }


def copy_with_sidecars(src: str, dst_dir: str) -> tuple[str, list[str]]:
    """复制主库与 WAL/SHM 边车文件；返回 (副本主库路径, 已复制文件列表)。"""
    copied = []
    dst = os.path.join(dst_dir, os.path.basename(src))
    shutil.copy2(src, dst)
    copied.append(dst)
    for suffix in ("-wal", "-shm"):
        side = src + suffix
        if os.path.exists(side):
            shutil.copy2(side, dst + suffix)
            copied.append(dst + suffix)
    return dst, copied


def connect_ro(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def columns_of(conn: sqlite3.Connection, table: str) -> list[dict]:
    rows = conn.execute(f"PRAGMA table_info({qi(table)})").fetchall()
    return [
        {
            "cid": r["cid"],
            "name": r["name"],
            "type": r["type"],
            "notnull": bool(r["notnull"]),
            "default": r["dflt_value"],
            "pk": bool(r["pk"]),
        }
        for r in rows
    ]


def indexes_of(conn: sqlite3.Connection, table: str) -> list[dict]:
    out = []
    for idx in conn.execute(f"PRAGMA index_list({qi(table)})").fetchall():
        cols = [c["name"] for c in conn.execute(f"PRAGMA index_info({qi(idx['name'])})").fetchall()]
        out.append(
            {
                "name": idx["name"],
                "unique": bool(idx["unique"]),
                "origin": idx["origin"],
                "partial": bool(idx["partial"]),
                "columns": cols,
            }
        )
    return out


def safe_scalar(conn: sqlite3.Connection, sql: str, args: tuple = ()):
    try:
        row = conn.execute(sql, args).fetchone()
        return None if row is None else row[0]
    except sqlite3.Error as exc:
        return {"error": str(exc)}


def table_quality(conn: sqlite3.Connection, table: str, cols: list[dict]) -> dict:
    names = {c["name"] for c in cols}
    total = safe_scalar(conn, f"SELECT COUNT(*) FROM {qi(table)}")
    result: dict = {"rows": total}

    content_col = next((c for c in CONTENT_COLUMNS if c in names), None)
    if content_col:
        q = qi(content_col)
        result["content_column"] = content_col
        result["empty_content"] = safe_scalar(
            conn,
            f"SELECT COUNT(*) FROM {qi(table)} WHERE {q} IS NULL OR TRIM({q}) = ''",
        )
        result["overlong_content_gt_%d" % MAX_CONTENT_LEN] = safe_scalar(
            conn,
            f"SELECT COUNT(*) FROM {qi(table)} WHERE LENGTH({q}) > ?",
            (MAX_CONTENT_LEN,),
        )

    if "sha256" in names:
        result["distinct_sha256"] = safe_scalar(
            conn,
            f"SELECT COUNT(DISTINCT sha256) FROM {qi(table)} WHERE sha256 IS NOT NULL AND sha256 <> ''",
        )
        result["duplicate_sha256_rows"] = safe_scalar(
            conn,
            f"SELECT COALESCE(SUM(c - 1), 0) FROM "
            f"(SELECT sha256, COUNT(*) c FROM {qi(table)} "
            f"WHERE sha256 IS NOT NULL AND sha256 <> '' GROUP BY sha256 HAVING c > 1)",
        )

    if "ref" in names:
        result["has_source_ref"] = safe_scalar(
            conn,
            f"SELECT COUNT(*) FROM {qi(table)} WHERE ref IS NOT NULL AND TRIM(ref) <> ''",
        )

    if "event_id" in names:
        result["has_event_id"] = safe_scalar(
            conn,
            f"SELECT COUNT(*) FROM {qi(table)} WHERE event_id IS NOT NULL",
        )

    time_col = next((c for c in TIME_COLUMNS if c in names), None)
    if time_col:
        q = qi(time_col)
        now = time.time()
        result["time_column"] = time_col
        result["time_bad_nonpositive"] = safe_scalar(
            conn, f"SELECT COUNT(*) FROM {qi(table)} WHERE {q} IS NOT NULL AND {q} <= 0"
        )
        result["time_bad_too_old"] = safe_scalar(
            conn,
            f"SELECT COUNT(*) FROM {qi(table)} WHERE {q} IS NOT NULL AND {q} > 0 AND {q} < ?",
            (MIN_SANE_TS,),
        )
        result["time_bad_future"] = safe_scalar(
            conn,
            f"SELECT COUNT(*) FROM {qi(table)} WHERE {q} IS NOT NULL AND {q} > ?",
            (now + TIME_FUTURE_TOLERANCE,),
        )
    return result


def inventory(db_path: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="inv_") as tmp:
        before = fingerprint(db_path)
        copy_path, copied = copy_with_sidecars(db_path, tmp)
        after = fingerprint(db_path)
        stable = (before["size"] == after["size"]
                  and before["mtime_ns"] == after["mtime_ns"]
                  and before["sha256"] == after["sha256"])

        conn = connect_ro(copy_path)
        try:
            integrity = safe_scalar(conn, "PRAGMA integrity_check")
            objects = conn.execute(
                "SELECT name, type FROM sqlite_master "
                "WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' "
                "ORDER BY type, name"
            ).fetchall()
            tables = []
            for obj in objects:
                name = obj["name"]
                if obj["type"] == "view":
                    tables.append({"name": name, "type": "view"})
                    continue
                cols = columns_of(conn, name)
                tables.append(
                    {
                        "name": name,
                        "type": "table",
                        "columns": cols,
                        "indexes": indexes_of(conn, name),
                        "quality": table_quality(conn, name, cols),
                    }
                )
        finally:
            conn.close()

        return {
            "source": db_path,
            "source_size_bytes": before["size"],
            "source_sha256_before": before["sha256"],
            "source_sha256_after": after["sha256"],
            "source_stable_during_copy": stable,
            "copied_files": [os.path.basename(p) for p in copied],
            "integrity_check": integrity,
            "object_count": len([t for t in tables if t["type"] == "table"]),
            "tables": tables,
        }


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only SQLite inventory (copy then query).")
    ap.add_argument("--db", required=True, help="源库路径（只读，不会被直接连接）")
    ap.add_argument("--json-out", default="", help="把结果写到该 JSON 文件")
    args = ap.parse_args()

    if not os.path.isfile(args.db):
        payload = {
            "source": args.db,
            "status": "SOURCE_MISSING",
            "message": "源库文件不存在；未执行复制，也未产生任何查询结果。",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if args.json_out:
            with open(args.json_out, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
        return 2

    try:
        payload = inventory(args.db)
    except Exception as exc:  # 保留错误现场，退出码非 0
        payload = {"source": args.db, "status": "ERROR", "message": repr(exc)}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if args.json_out:
            with open(args.json_out, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
        return 1

    payload["status"] = "OK"
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            fh.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
