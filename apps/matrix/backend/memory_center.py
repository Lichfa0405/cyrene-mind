"""Matrix's bounded, read-only projection of public Memory's storage schema.

Source contract: cyrene-memory @ 183e52bd1ebc5e60adeda0511d9b4e128ad333c3,
storage.py, page_api.py and reflection_authority.py. The page API initializes
plugin-owned storage, exposes writes and unscoped archive filenames, so it
cannot be imported by the independent Matrix process. Reuse its table/column
semantics, not those unsafe entry points. No dependency on Memory's runtime.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

try:
    from .aggregator import DataSourceUnavailable
except ImportError:  # standalone script
    from aggregator import DataSourceUnavailable


MAX_PAGE = 10000
MAX_LIMIT = 100
MAX_QUERY = 500
MAX_DETAIL = 65536
MAX_LINKS = 100
PREVIEW = 600
MAX_PROVENANCE_BODY = 1000000


class Source(NamedTuple):
    table: str
    owner: str
    columns: tuple[str, ...]
    id: str
    role: str
    source: str
    record_type: str
    content: str
    created: str
    updated: str
    # SQL constants only; never interpolate request data.
    guard: str = ""


# Public Memory stores seconds since Unix epoch (REAL). Null time means
# unknown, not zero. A relation row has a fixed opaque identifier 'state'.
SOURCES = {
    "event_stream": Source(
        "event_stream", "user_id", ("id", "role", "content", "kind", "source", "created_at"),
        "m.id", "m.role", "COALESCE(m.source,'unknown')", "m.kind", "m.content",
        "m.created_at", "NULL"),
    "raw_logs": Source(
        "raw_logs", "user_id", ("id", "role", "content", "created_at"),
        "m.id", "m.role", "'raw_logs'", "'raw_logs'", "m.content", "m.created_at", "NULL"),
    "l0": Source(
        "l0_profile", "user_id", ("id", "category", "key", "value", "created_at", "updated_at"),
        "m.id", "'other'", "'l0'", "m.category", "m.key || '：' || m.value",
        "m.created_at", "m.updated_at"),
    "l1": Source(
        "l1_working", "user_id", ("id", "key", "value", "updated_at"),
        "m.id", "'other'", "'l1'", "'l1'", "m.key || '：' || m.value", "NULL", "m.updated_at"),
    "l2": Source(
        "l2_events", "user_id", ("id", "content", "created_at", "event_time"),
        "m.id", "'other'", "'l2'", "'l2'", "m.content", "m.created_at", "NULL"),
    "auto_facts": Source(
        "auto_facts", "user_id", ("id", "kind", "value", "event_id"),
        "m.id", "'other'", "'auto_facts'", "m.kind", "m.value",
        "e.created_at", "NULL",
        # auto_facts' persisted uniqueness is GLOBAL (kind,value), and last
        # writer can change event_id, surface, session, hits, last_seen across
        # owners. Only show the immutable value when the currently associated
        # exact-owner event independently contains that literal. Never expose
        # the shared usage/last-writer fields or infer ownership from equality.
        "JOIN event_stream e ON typeof(m.event_id)='integer' AND e.id=m.event_id "
        "AND typeof(e.user_id)='text' AND e.user_id COLLATE BINARY=m.user_id COLLATE BINARY "
        "AND typeof(m.value)='text' AND length(m.value)>0 "
        "AND instr(e.content,m.value)>0"),
    "relationship": Source(
        "relationship_state", "user_id", ("stage", "recent_mood", "updated_at"),
        "'state'", "'other'", "'relationship'", "'relationship'",
        "COALESCE(m.stage,'') || ' · ' || COALESCE(m.recent_mood,'')",
        "NULL", "m.updated_at"),
    "tasks": Source(
        "tasks", "user_id", ("id", "title", "summary", "status", "created_at", "updated_at"),
        "m.id", "'other'", "'tasks'", "m.status",
        "m.title || CASE WHEN m.summary IS NULL OR m.summary='' THEN '' ELSE char(10)||m.summary END",
        "m.created_at", "m.updated_at"),
    "reflection": Source(
        "reflection_batches", "user_id", ("batch_id", "state", "created_at", "updated_at"),
        "m.batch_id", "'other'", "'reflection'", "m.state", "'反思批次 · ' || m.state",
        "m.created_at", "m.updated_at"),
    "reflection_work": Source(
        "reflection_work", "owner", ("request_id", "mode", "state"),
        "m.request_id", "'other'", "'reflection_work'", "m.state",
        "'反思原料批次 · ' || m.mode || ' · ' || m.state", "NULL", "NULL"),
    "archives": Source(
        "archive_batches", "user_id", ("archive_id", "source_kind", "state", "created_at", "committed_at"),
        "m.archive_id", "'other'", "'archives'", "m.state",
        "'归档批次 · ' || m.source_kind || ' · ' || m.state", "m.created_at", "m.committed_at"),
}


def _owned(alias: str, column: str) -> str:
    return f"typeof({alias}.{column})='text' AND {alias}.{column} COLLATE BINARY=? COLLATE BINARY"


def _numeric(expr: str) -> str:
    # Non-finite REAL values cannot be serialized into a stable cursor,
    # and were already displayed as unknown. Sort them with other unknowns.
    return (f"CASE WHEN typeof({expr})='integer' OR "
            f"(typeof({expr})='real' AND {expr} BETWEEN -1.7976931348623157e308 "
            f"AND 1.7976931348623157e308) THEN {expr} END")


def _text(value, max_chars: int = MAX_DETAIL) -> str:
    return value[:max_chars] if isinstance(value, str) else ""


def _timestamp(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        return None
    try:
        return datetime.fromtimestamp(value, UTC).isoformat()
    except (OverflowError, ValueError, OSError):
        return None


def _date(value, *, inclusive_end=False):
    if value is None or value == "":
        return None
    if type(value) is not str or len(value) > 40:
        raise ValueError("invalid_time_range")
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            dt = datetime.fromisoformat(value).replace(tzinfo=UTC)
            if inclusive_end:
                dt += timedelta(days=1)
            return dt.timestamp()
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.timestamp()
    except (ValueError, OverflowError, OSError):
        raise ValueError("invalid_time_range") from None


def _int(value, minimum, maximum):
    if type(value) is str and re.fullmatch(r"[1-9]\d{0,8}", value):
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("invalid_pagination")
    return value


def _cursor_seek(anchor, kind):
    """Return a constant SQL seek predicate and validated, bound frontier."""
    if anchor is None:
        return None, []
    if type(anchor) is not dict or set(anchor) != {"time", "category", "id"}:
        raise ValueError("invalid_cursor")
    stamp, category, ident = anchor["time"], anchor["category"], anchor["id"]
    if (stamp is not None and not (
            type(stamp) is int and -9223372036854775808 <= stamp <= 9223372036854775807
            or type(stamp) is float and math.isfinite(stamp))):
        raise ValueError("invalid_cursor")
    if (type(category) is not str or category not in SOURCES
            or kind != "all" and category != kind
            or type(ident) is not str or not 0 < len(ident) <= 200 or "\x00" in ident):
        raise ValueError("invalid_cursor")
    try:
        ident.encode("utf-8")
    except UnicodeError:
        raise ValueError("invalid_cursor") from None
    # Matches ORDER BY timestamp DESC (NULL last), category ASC, id DESC.
    # The last tuple is a strict boundary, including for the NULL partition.
    tie = "(category COLLATE BINARY>? COLLATE BINARY OR " \
          "(category COLLATE BINARY=? COLLATE BINARY AND id COLLATE BINARY<? COLLATE BINARY))"
    clock = "COALESCE(created,updated)"
    if stamp is None:
        return f"({clock} IS NULL AND {tie})", [category, category, ident]
    return (
        f"({clock} IS NULL OR {clock}<? OR ({clock}=? AND {tie}))",
        [stamp, stamp, category, category, ident],
    )


def _positive_id(value):
    return type(value) is int and 0 < value <= 9223372036854775807


def _fields(conn, table):
    # Only called with hardcoded source names. Reject view substitution.
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=? COLLATE BINARY",
                        (table,)).fetchone():
        return set()
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _source_available(conn, source: Source):
    return {source.owner, *source.columns} <= _fields(conn, source.table)


def _source_sql(kind, source: Source):
    # Bound all output at the SQL projection boundary. Search applies to the
    # actual body (not just preview), while response pagination limits output.
    return (
        f"SELECT '{kind}' AS category, CAST({source.id} AS TEXT) AS id, "
        f"{source.role} AS role, {source.source} AS source, {source.record_type} AS record_type, "
        f"{source.content} AS body, {_numeric(source.created)} AS created, "
        f"{_numeric(source.updated)} AS updated, "
        f"{_numeric('m.event_time' if kind == 'l2' else 'NULL')} AS event_time "
        f"FROM {source.table} m {source.guard} "
        f"WHERE {_owned('m', source.owner)} AND length(CAST({source.id} AS TEXT)) BETWEEN 1 AND 200"
    )


class MemoryCenter:
    """Fixed owner, fixed database path, bounded parameterized read operations."""

    def __init__(self, db_dir, owner):
        if type(owner) is not str or not owner.strip():
            raise ValueError("invalid_subject")
        self.owner = owner
        self.path = Path(db_dir).resolve() / "cyrene_memory.db"

    @contextmanager
    def _read(self):
        conn = None
        try:
            # as_uri correctly percent-escapes filename characters such as ?.
            conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=2)
            conn.row_factory = sqlite3.Row
            deadline = time.monotonic() + 5.0
            conn.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10000)
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("BEGIN")
            yield conn
        except sqlite3.Error:
            raise DataSourceUnavailable("memory") from None
        finally:
            if conn is not None:
                conn.close()

    def _available(self, conn):
        result = {kind: _source_available(conn, src) for kind, src in SOURCES.items()}
        if not {"id", "content", "user_id", "created_at"} <= _fields(conn, "event_stream"):
            result["auto_facts"] = False
        return result

    def _metadata(self, conn, available, *, include_counts=True):
        categories = []
        for kind, src in SOURCES.items():
            count = None
            if include_counts and available[kind]:
                count = conn.execute("SELECT COUNT(*) FROM (" + _source_sql(kind, src) + ")",
                                     (self.owner,)).fetchone()[0]
            categories.append({"category": kind, "available": available[kind], "count": count,
                               "status": "available" if available[kind] else "unavailable",
                               **({"coverage": "verified_event_only"} if kind == "auto_facts" else {})})
        if not include_counts:
            # First-page counts and source choices are a snapshot. Continuations
            # carry only category availability (no repeated expensive scans).
            return categories, []
        source_values = set(kind for kind in SOURCES if available[kind] and kind != "event_stream")
        if available["event_stream"]:
            source_values.update(
                row[0] for row in conn.execute(
                    "SELECT DISTINCT COALESCE(source,'unknown') AS s FROM event_stream "
                    "WHERE " + _owned("event_stream", "user_id") +
                    " AND typeof(COALESCE(source,'unknown'))='text' "
                    "AND length(COALESCE(source,'unknown')) BETWEEN 1 AND 200 "
                    "ORDER BY s COLLATE BINARY LIMIT 100", (self.owner,))
            )
        return categories, sorted(source_values)

    def capabilities(self):
        with self._read() as conn:
            categories, sources = self._metadata(conn, self._available(conn))
            return {"kinds": list(SOURCES), "categories": categories, "sources": sources}

    @staticmethod
    def _record(row, *, detail=False):
        body = row["body"]
        limit = MAX_DETAIL if detail else PREVIEW
        return {
            "category": row["category"], "kind": row["category"], "id": row["id"],
            "role": _text(row["role"], 64) or "other",
            "source": _text(row["source"], 200) or "unknown",
            "record_type": _text(row["record_type"], 200),
            "content": _text(body, limit), "preview": _text(body, PREVIEW),
            "truncated": row["body_length"] > limit,
            "created_at": _timestamp(row["created"]), "updated_at": _timestamp(row["updated"]),
            "event_time": _timestamp(row["event_time"]),
        }

    def records(self, *, q="", start=None, end=None, kind="all", source=None, page=1, limit=20,
                cursor_mode=False, anchor=None, task_status=None):
        """List bounded records. Cursor mode uses an internal trusted seek anchor.

        The HTTP server owns opaque token issuance/validation. No cursor state
        is persisted in Memory; each call takes an independent read snapshot.
        The first page alone computes counts. Existing numbered pages remain
        compatible for callers that did not opt into cursor mode.
        """
        if type(kind) is not str or (kind != "all" and kind not in SOURCES):
            raise ValueError("invalid_kind")
        if type(q) is not str or len(q) > MAX_QUERY or "\x00" in q:
            raise ValueError("invalid_query")
        if source == "":
            source = None
        if source is not None and (type(source) is not str or len(source) > 200 or "\x00" in source):
            raise ValueError("invalid_source")
        page = _int(page, 1, MAX_PAGE)
        limit = _int(limit, 1, MAX_LIMIT)
        if type(cursor_mode) is not bool or (cursor_mode and page != 1) or (not cursor_mode and anchor is not None):
            raise ValueError("invalid_pagination")
        seek, seek_values = _cursor_seek(anchor, kind) if cursor_mode else (None, [])
        first_page = not cursor_mode or anchor is None
        lower = _date(start)
        upper = _date(end, inclusive_end=True)
        upper_inclusive = type(end) is str and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", end)
        if lower is not None and upper is not None and (lower > upper or (lower == upper and not upper_inclusive)):
            raise ValueError("invalid_time_range")
        params = []
        predicates = []
        if task_status is not None:
            if kind != "tasks" or task_status not in ("active", "paused", "done", "other"):
                raise ValueError("invalid_task_status")
            if task_status == "other":
                predicates.append("(record_type IS NULL OR record_type COLLATE BINARY NOT IN ('active','paused','done'))")
            else:
                predicates.append("record_type COLLATE BINARY=?")
                params.append(task_status)
        if q:
            # Literal substring, not LIKE pattern; lower is ASCII-insensitive
            # on built-in SQLite, non-ASCII matches exact code points.
            predicates.append("instr(lower(COALESCE(body,'')),lower(?))>0")
            params.append(q)
        if lower is not None:
            predicates.append("COALESCE(created,updated)>=?")
            params.append(lower)
        if upper is not None:
            predicates.append("COALESCE(created,updated)" + ("<=?" if upper_inclusive else "<?"))
            params.append(upper)
        if source is not None:
            predicates.append("source COLLATE BINARY=? COLLATE BINARY")
            params.append(source)
        where = " WHERE " + " AND ".join(predicates) if predicates else ""
        with self._read() as conn:
            available = self._available(conn)
            categories, sources = self._metadata(conn, available, include_counts=first_page)
            selected = [k for k in SOURCES if available[k] and (kind == "all" or kind == k)]
            items, total = [], 0 if first_page else None
            next_anchor, has_more = None, False
            if selected:
                union = " UNION ALL ".join(_source_sql(k, SOURCES[k]) for k in selected)
                args = [self.owner] * len(selected) + params
                if first_page:
                    total = conn.execute("SELECT COUNT(*) FROM (" + union + ")" + where, args).fetchone()[0]
                row_where = where
                if seek is not None:
                    row_where += (" AND " if where else " WHERE ") + seek
                    args += seek_values
                sql = ("SELECT category,id,substr(role,1,64) AS role,substr(source,1,200) AS source,"
                       "substr(record_type,1,200) AS record_type, "
                       + ("substr(COALESCE(body,''),max(1,instr(lower(COALESCE(body,'')),lower(?))-80),?) AS body, " if q else "substr(COALESCE(body,''),1,?) AS body, ") +
                       "length(COALESCE(body,'')) AS body_length,"
                       " created,updated,event_time,COALESCE(created,updated) AS sort_time FROM (" + union + ")" + row_where +
                       " ORDER BY COALESCE(created,updated) DESC, category COLLATE BINARY ASC,"
                       " id COLLATE BINARY DESC LIMIT ?" + ("" if cursor_mode else " OFFSET ?"))
                preview_args = [q, PREVIEW] if q else [PREVIEW]
                page_args = [limit + 1] if cursor_mode else [limit, (page - 1) * limit]
                rows = conn.execute(sql, [*preview_args, *args, *page_args]).fetchall()
                if cursor_mode:
                    # Public source schema keys make (category,id) unique.
                    # If a malformed table or duplicate join violates that
                    # contract at the frontier, keyset paging would silently
                    # lose identical tuples. Inspect the extra row as well.
                    positions = {(row["sort_time"], row["category"], row["id"]) for row in rows}
                    if len(positions) != len(rows):
                        raise DataSourceUnavailable("memory")
                    has_more = len(rows) > limit
                    rows = rows[:limit]
                    if has_more:
                        frontier = rows[-1]
                        next_anchor = {"time": frontier["sort_time"], "category": frontier["category"],
                                       "id": frontier["id"]}
                        # Fail closed if a malformed source somehow escaped
                        # the expected schema and cannot form a valid anchor.
                        _cursor_seek(next_anchor, kind)
                items = [self._record(row) for row in rows]
            payload = {"items": items, "total": total, "page": page, "limit": limit,
                       "categories": categories, "sources": sources}
            if cursor_mode:
                payload.update(has_more=has_more, next_anchor=next_anchor)
            return payload

    def _owned_row(self, conn, table, owner_field, id_field, id_value, required, text_limit=None):
        if not {owner_field, id_field, *required} <= _fields(conn, table):
            return None
        # Limit potentially large bodies before transporting them to Python.
        extra = f" AND length(t.{text_limit}) <= {MAX_PROVENANCE_BODY}" if text_limit else ""
        rows = conn.execute(
            f"SELECT * FROM {table} t WHERE {_owned('t', owner_field)} "
            f"AND t.{id_field} COLLATE BINARY=? COLLATE BINARY" + extra + " LIMIT 2",
            (self.owner, id_value)).fetchall()
        return rows[0] if len(rows) == 1 else None

    def _raw(self, conn, ident):
        return self._owned_row(conn, "raw_logs", "user_id", "id", ident,
                               ("role", "content", "created_at", "expires_at"), text_limit="content")

    def _event(self, conn, ident):
        return self._owned_row(conn, "event_stream", "user_id", "id", ident,
                               ("session", "kind", "role", "content", "sha256", "ref", "source", "created_at"),
                               text_limit="content")

    @staticmethod
    def _digest(row, *, raw=False):
        fields = (("id", "user_id", "role", "content", "created_at", "expires_at") if raw else
                  ("id", "session", "user_id", "kind", "role", "content", "sha256", "ref", "source", "created_at"))
        try:
            # Compatibility with Memory storage._source_sha256; this is a
            # verifier only. No write paths and no guessed source links.
            return hashlib.sha256(json.dumps(
                {key: row[key] for key in fields}, ensure_ascii=True, sort_keys=True,
                separators=(",", ":"),
            ).encode("ascii")).hexdigest()
        except (TypeError, ValueError, KeyError, IndexError):
            return None

    def _raw_event_relation(self, conn, kind, ident):
        fields = {"raw_id", "event_id", "owner", "raw_sha256", "event_sha256"}
        if not fields <= _fields(conn, "reflection_raw_event_links"):
            return None
        field = "raw_id" if kind == "raw_logs" else "event_id"
        matches = conn.execute("SELECT raw_id,event_id,raw_sha256,event_sha256 "
                           "FROM reflection_raw_event_links t "
                           "WHERE " + _owned("t", "owner") + f" AND {field}=?",
                           (self.owner, ident)).fetchmany(2)
        row = matches[0] if len(matches) == 1 else None
        if row is None or not _positive_id(row["raw_id"]) or not _positive_id(row["event_id"]):
            return None
        # Enforce a one-to-one link even if an old/malformed schema lacks
        # the public PRIMARY KEY/UNIQUE constraints.
        ambiguity = conn.execute(
            "SELECT COUNT(*) FROM reflection_raw_event_links t WHERE "
            + _owned("t", "owner") + " AND (raw_id=? OR event_id=?)",
            (self.owner, row["raw_id"], row["event_id"]),
        ).fetchone()[0]
        if ambiguity != 1:
            return None
        raw, event = self._raw(conn, row["raw_id"]), self._event(conn, row["event_id"])
        if (raw is None or event is None
                or type(row["raw_sha256"]) is not str or type(row["event_sha256"]) is not str
                or self._digest(raw, raw=True) != row["raw_sha256"]
                or self._digest(event) != row["event_sha256"] or event["kind"] != "chat"
                or event["source"] != "live" or raw["role"] not in ("user", "assistant")
                or raw["role"] != event["role"] or raw["content"] != event["content"]):
            return None
        return {"category": "event_stream" if kind == "raw_logs" else "raw_logs",
                "id": str(row["event_id"] if kind == "raw_logs" else row["raw_id"]),
                "relation": "verified_raw_event"}

    @staticmethod
    def _csv_ids(value):
        if type(value) is not str or len(value) > MAX_LINKS * 21 or not re.fullmatch(r"[1-9]\d*(,[1-9]\d*)*", value):
            return []
        try:
            values = [int(part) for part in value.split(",")]
        except ValueError:
            return []
        if len(values) > MAX_LINKS or len(values) != len(set(values)) or not all(map(_positive_id, values)):
            return []
        return values

    @staticmethod
    def _json_digest(value, *, compact=True):
        try:
            args = {"ensure_ascii": False, "sort_keys": True}
            if compact:
                args.update(separators=(",", ":"), allow_nan=False)
            else:
                args.update(default=str)
            return hashlib.sha256(json.dumps(value, **args).encode("utf-8")).hexdigest()
        except (TypeError, ValueError, UnicodeError):
            return None

    def _legacy_batch_relations(self, conn, kind, ident):
        if kind == "reflection":
            row = self._owned_row(conn, "reflection_batches", "user_id", "batch_id", ident,
                                  ("raw_ids", "content_hash"))
            field = "raw_ids"
        else:
            row = self._owned_row(conn, "archive_batches", "user_id", "archive_id", ident,
                                  ("source_kind", "source_ids", "payload_sha256", "state"))
            if row is not None and row["source_kind"] != "raw_logs":
                return []
            field = "source_ids"
        ids = self._csv_ids(row[field]) if row is not None else []
        if not ids:
            return []
        rows = [self._raw(conn, raw_id) for raw_id in ids]
        if any(r is None for r in rows):
            # Committed archive typically deleted raw rows; can't link to
            # absent records, and must never traverse a database ZIP path.
            return []
        if any(type(r["created_at"]) not in (int, float) for r in rows):
            return []
        if kind == "reflection":
            # get_unreflected_l1 uses ORDER BY id ASC, not chronology.
            rows = sorted(rows, key=lambda r: r["id"])
            data = [[r["id"], r["role"], r["content"]] for r in rows]
            expected = row["content_hash"]
        else:
            # archive_batch_for_user explicitly sorts by creation then ID.
            rows = sorted(rows, key=lambda r: (r["created_at"], r["id"]))
            data = [dict(r) for r in rows]
            expected = row["payload_sha256"]
        actual = self._json_digest(data, compact=False)
        if actual is None or actual != expected:
            return []
        return [{"category": "raw_logs", "id": str(raw_id), "relation": "verified_batch_input"}
                for raw_id in ids]

    def _work_relations(self, conn, ident):
        row = self._owned_row(conn, "reflection_work", "owner", "request_id", ident,
                              ("manifest", "raw_ids", "event_ids", "mode", "state"), text_limit="manifest")
        if row is None or type(row["manifest"]) is not str or len(row["manifest"]) > 65536:
            return []
        if not {"database_id", "singleton"} <= _fields(conn, "reflection_authority_meta"):
            return []
        if not {"raw_id", "owner", "request_id", "state"} <= _fields(conn, "reflection_source_items"):
            return []
        database = conn.execute("SELECT database_id FROM reflection_authority_meta WHERE singleton=1").fetchmany(2)
        if len(database) != 1:
            return []
        if any(type(row[field]) is not str or len(row[field]) > MAX_LINKS * 22
               for field in ("raw_ids", "event_ids")):
            return []
        try:
            manifest = json.loads(row["manifest"])
            raw_ids = json.loads(row["raw_ids"])
            event_ids = json.loads(row["event_ids"])
        except (ValueError, RecursionError):
            return []
        if not isinstance(manifest, list) or not 0 < len(manifest) <= MAX_LINKS:
            return []
        if (not isinstance(raw_ids, list) or not 0 < len(raw_ids) <= MAX_LINKS
                or not all(map(_positive_id, raw_ids)) or raw_ids != sorted(set(raw_ids))
                or not isinstance(event_ids, list) or len(event_ids) > MAX_LINKS
                or not all(map(_positive_id, event_ids)) or len(event_ids) != len(set(event_ids))):
            return []
        if (row["mode"] == "thinker_review" and len(raw_ids) != len(event_ids)
                or row["mode"] == "legacy" and event_ids
                or row["mode"] not in ("legacy", "thinker_review")):
            return []
        expected_occupancy = "reserved" if row["state"] in ("reserved", "dispatched") else row["state"]
        if expected_occupancy not in ("reserved", "hold", "reviewed", "consumed"):
            return []
        occupants = conn.execute(
            "SELECT raw_id,state FROM reflection_source_items t WHERE " + _owned("t", "owner") +
            " AND request_id COLLATE BINARY=? COLLATE BINARY ORDER BY raw_id LIMIT ?",
            (self.owner, ident, MAX_LINKS + 1)).fetchall()
        if ([item["raw_id"] for item in occupants] != raw_ids
                or any(item["state"] != expected_occupancy for item in occupants)):
            return []
        if (any(not isinstance(item, dict) for item in manifest)
                or [item.get("raw_id") for item in manifest] != raw_ids):
            return []
        manifest_events = [item["event_id"] for item in manifest if "event_id" in item]
        if (not all(map(_positive_id, manifest_events))
                or sorted(manifest_events) != sorted(event_ids)):
            return []
        result = []
        for item in manifest:
            if (item.get("owner") != self.owner or item.get("database_id") != database[0][0]
                    or type(item.get("raw_id")) is not int):
                return []
            raw_id = item["raw_id"]
            raw = self._raw(conn, raw_id)
            if raw is None:
                return []
            raw_fields = ("id", "user_id", "role", "content", "created_at", "expires_at")
            digest = self._json_digest({field: raw[field] for field in raw_fields})
            if digest is None or digest != item.get("sha256"):
                return []
            result.append({"category": "raw_logs", "id": str(raw_id), "relation": "verified_batch_input"})
            if "event_id" not in item:
                continue
            event_id = item["event_id"]
            event = self._event(conn, event_id)
            link = self._raw_event_relation(conn, "raw_logs", raw_id)
            if (event is None or type(item.get("event_sha256")) is not str
                    or self._json_digest(dict(event)) != item["event_sha256"]
                    or link is None or link["id"] != str(event_id)):
                return []
            result.append({"category": "event_stream", "id": str(event_id), "relation": "verified_batch_input"})
        return result

    def detail(self, kind, id):
        if type(kind) is not str or kind not in SOURCES:
            raise ValueError("invalid_kind")
        if type(id) is int and _positive_id(id):
            id = str(id)
        if type(id) is not str or not 0 < len(id) <= 200 or "\x00" in id:
            raise ValueError("invalid_id")
        with self._read() as conn:
            if not self._available(conn)[kind]:
                raise LookupError("not_found")
            sql = ("SELECT category,id,substr(role,1,64) AS role,substr(source,1,200) AS source,"
                   "substr(record_type,1,200) AS record_type, substr(COALESCE(body,''),1,?) AS body,"
                   " length(COALESCE(body,'')) AS body_length,created,updated,event_time"
                   " FROM (" + _source_sql(kind, SOURCES[kind]) + ")"
                   " WHERE id COLLATE BINARY=? COLLATE BINARY LIMIT 2")
            rows = conn.execute(sql, (MAX_DETAIL, self.owner, id)).fetchall()
            if len(rows) != 1:
                raise LookupError("not_found")
            item = self._record(rows[0], detail=True)
            links = []
            if (kind in ("event_stream", "raw_logs") and re.fullmatch(r"[1-9]\d{0,18}", id)
                    and _positive_id(int(id))):
                link = self._raw_event_relation(conn, kind, int(id))
                if link:
                    links.append(link)
            elif kind == "auto_facts":
                fact = self._owned_row(conn, "auto_facts", "user_id", "id", id, ("event_id",))
                if fact is not None and _positive_id(fact["event_id"]):
                    links.append({"category": "event_stream", "id": str(fact["event_id"]),
                                  "relation": "stored_fact_event"})
            elif kind in ("reflection", "archives"):
                links = self._legacy_batch_relations(conn, kind, id)
            elif kind == "reflection_work":
                links = self._work_relations(conn, id)
            item["relations"] = links
            item["provenance_status"] = "verified" if links else "unavailable"
            return item
