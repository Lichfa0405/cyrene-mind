"""Offline L0 profile projection CLI (Issue #8).

Reads normalized S3-22 JSONL rows whose ``source_table`` is ``l0_profile`` and
projects them into per-subject versioned ``profile_snapshots`` in a temporary
SQLite database. Rows from other source tables (``event_stream``,
``l2_events``) are counted and skipped, so a real ``s3_22_extract.py`` output
can be fed in directly. The pure ordering/conflict rules live in
``cyrene_mind.application.profile_projection``; this script owns the transaction
and the report.

Default is a dry-run that reads the target database and prints the plan. It
opens an existing target with ``mode=ro`` and never applies pragmas, creates
tables or runs migrations; a missing target is planned as an empty database
without creating a file. ``--write`` is the only mode that opens a writable
``SQLiteStore``; it applies one transaction per subject, then reads the result
back through the normal ``get_profile`` path to verify the projected values and
source fields.

Before ``--write`` opens an existing target as writable, the target is checked
in read-only mode. It must be a Core database (``schema_version`` plus the
current Core tables and columns) or a file with no user schema objects at all,
which ``--write`` may initialise. Anything else -- a plugin database, a database
that only mimics ``schema_version``, or an unsupported schema -- is refused with
a diagnostic and exit code 2 *before* WAL, schema creation or migration runs. A
missing target is still created by an explicit ``--write``.

Re-running the same input is a no-op: no new version and no new row.

Usage::

    python tools/l0_profile_projection.py --input rows.jsonl --db /tmp/core.db
    python tools/l0_profile_projection.py --input rows.jsonl --db /tmp/core.db --write
    python tools/l0_profile_projection.py --input rows.jsonl --db /tmp/core.db --write --json report.json

Exit codes: 0 = clean, 1 = conflicts or rejected rows were reported,
2 = usage / file / database error.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Final

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cyrene_mind.adapters.sqlite_schema import (  # noqa: E402
    CURRENT_SCHEMA_VERSION,
    SchemaVersionError,
    create_schema_v1,
    read_schema_version,
)
from cyrene_mind.adapters.sqlite_store import SQLiteStore, utc_from_text  # noqa: E402
from cyrene_mind.application.profile_projection import (  # noqa: E402
    ENTRY_SCHEMA,
    FindingKind,
    L0ProfileRow,
    ProfileProjectionError,
    ProfileSnapshotStore,
    ProjectionFinding,
    ProjectionReport,
    SubjectProjection,
    apply_subject,
    parse_row,
    plan_subject,
)
from cyrene_mind.domain.models import ProfileSnapshot  # noqa: E402
from cyrene_mind.errors import CyreneError  # noqa: E402

DEFAULT_SOURCE_TABLE: Final = "l0_profile"


def _core_schema_contract() -> dict[str, frozenset[str]]:
    """Derive the canonical Core table/column set from the schema definition.

    Building the schema in memory keeps the identity check aligned with
    ``SCHEMA_V1`` instead of maintaining a second hand-written list. The
    ``schema_version`` table is created by ``SQLiteStore`` outside
    ``SCHEMA_V1``, so it is added explicitly.
    """

    conn = sqlite3.connect(":memory:")
    try:
        create_schema_v1(conn)
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT GLOB 'sqlite_*'"
            )
        ]
        return {
            table: frozenset(
                str(row[1])
                for row in conn.execute(f'PRAGMA table_info("{table}")')
            )
            for table in tables
        }
    finally:
        conn.close()


_CORE_SCHEMA_CONTRACT: Final = _core_schema_contract()


class UnsupportedTargetSchema(ValueError):
    """The existing target database is not a schema this build can plan on."""


class ReadOnlyProfileStore:
    """Read an existing target without creating files or changing its schema.

    Dry-run must not apply ``PRAGMA journal_mode = WAL``, create tables, or run
    migrations. When the database has no ``-wal``/``-journal`` sidecar, the
    connection uses SQLite's ``immutable=1`` read-only mode, which also avoids
    creating ``-shm``/``-wal`` files. If a sidecar already exists, ``mode=ro``
    reads the committed WAL without touching the main database. ``save_profile``
    is deliberately unavailable either way.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.state = "empty"
        has_sidecar = Path(str(path) + "-wal").exists() or Path(
            str(path) + "-journal"
        ).exists()
        query = "mode=ro" if has_sidecar else "immutable=1"
        uri = f"{path.resolve().as_uri()}?{query}"
        self._conn = sqlite3.connect(uri, uri=True)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA query_only = ON")
        try:
            self._validate_schema()
        except BaseException:
            self._conn.close()
            raise

    def _validate_schema(self) -> None:
        """Reject anything that is not a Core database or a genuinely empty file.

        This runs on a read-only connection, before ``--write`` constructs a
        writable ``SQLiteStore``. The check therefore cannot rely on the file
        name: a plugin database or a database that merely contains a
        ``schema_version`` row must fail here, not after WAL or schema
        initialisation has modified it.

        "Empty" means no user schema objects at all. Internal ``sqlite_*``
        objects are excluded with a literal prefix match (``GLOB``), because
        ``LIKE 'sqlite_%'`` would also treat a user table named
        ``sqliteXnotes`` as internal. Views and triggers are schema objects
        too, so a view-only database is not empty and must pass the Core
        contract check below.
        """

        try:
            user_objects = [
                (str(row[0]), str(row[1]))
                for row in self._conn.execute(
                    "SELECT type, name FROM sqlite_master "
                    "WHERE name NOT GLOB 'sqlite_*'"
                )
            ]
        except sqlite3.DatabaseError as exc:
            raise UnsupportedTargetSchema(
                f"not a Core database: cannot read the target schema: {exc}"
            ) from exc
        if not user_objects:
            self.state = "empty"
            return
        tables = {name for kind, name in user_objects if kind == "table"}
        if "schema_version" not in tables:
            raise UnsupportedTargetSchema(
                "not a Core database: existing database has schema objects but "
                "no schema_version; this legacy schema is not supported"
            )
        try:
            version = read_schema_version(self._conn)
        except SchemaVersionError as exc:
            raise UnsupportedTargetSchema(exc.message) from exc
        if version != CURRENT_SCHEMA_VERSION:
            raise UnsupportedTargetSchema(
                f"schema_version {version!r} is not supported by this build "
                f"(supported: {CURRENT_SCHEMA_VERSION})"
            )
        missing_tables = sorted(set(_CORE_SCHEMA_CONTRACT) - tables)
        if missing_tables:
            raise UnsupportedTargetSchema(
                "not a Core database: missing Core table(s): "
                + ", ".join(missing_tables)
            )
        for table in sorted(_CORE_SCHEMA_CONTRACT):
            columns = {
                str(row[1])
                for row in self._conn.execute(f'PRAGMA table_info("{table}")')
            }
            missing = sorted(_CORE_SCHEMA_CONTRACT[table] - columns)
            if missing:
                raise UnsupportedTargetSchema(
                    f"not a Core database: Core table {table} is missing "
                    "column(s): " + ", ".join(missing)
                )
        self.state = f"v{version}"

    def get_profile(self, subject_id: str) -> ProfileSnapshot | None:
        row = self._conn.execute(
            "SELECT subject_id, version, payload_json, created_at "
            "FROM profile_snapshots WHERE subject_id = ? "
            "ORDER BY version DESC LIMIT 1",
            (subject_id,),
        ).fetchone()
        if row is None:
            return None
        attributes = json.loads(str(row["payload_json"]))
        if not isinstance(attributes, dict):
            raise ValueError(
                f"profile payload for {subject_id!r} is not a JSON object"
            )
        return ProfileSnapshot(
            subject_id=str(row["subject_id"]),
            version=int(row["version"]),
            attributes=attributes,
            updated_at=utc_from_text(str(row["created_at"])),
        )

    def save_profile(self, _snapshot: ProfileSnapshot) -> None:
        raise RuntimeError("read-only plan cannot write a profile snapshot")

    def transaction(self) -> AbstractContextManager[None]:
        return nullcontext()

    def close(self) -> None:
        self._conn.close()


class EmptyProfileStore:
    """Plan against a missing target as if it were an empty database."""

    def get_profile(self, _subject_id: str) -> ProfileSnapshot | None:
        return None

    def save_profile(self, _snapshot: ProfileSnapshot) -> None:
        raise RuntimeError("empty plan store cannot write a profile snapshot")

    def transaction(self) -> AbstractContextManager[None]:
        return nullcontext()

    def close(self) -> None:
        return None


@dataclass(frozen=True, slots=True)
class SubjectRun:
    """One subject result plus the read-back evidence after a write."""

    projection: SubjectProjection
    readback: dict[str, object] | None = None


def _error_finding(
    detail: str,
    *,
    line_no: int | None = None,
    subject_id: str | None = None,
    key: str | None = None,
) -> ProjectionFinding:
    return ProjectionFinding(
        subject_id=subject_id,
        key=key,
        kind=FindingKind.ERROR,
        detail=detail,
        line_no=line_no,
    )


def _row_source_table(raw: Mapping[str, object]) -> str | None:
    value = raw.get("source_table")
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def load_rows(
    path: Path, *, source_table: str
) -> tuple[list[L0ProfileRow], list[ProjectionFinding], int]:
    """Read JSONL, keeping the target source and skipping the rest.

    A real ``s3_22_extract.py`` file contains ``event_stream``, ``l2_events``
    and ``l0_profile`` rows. The projection only owns ``l0_profile``; the other
    tables are counted and skipped rather than treated as malformed rows.
    """

    rows: list[L0ProfileRow] = []
    errors: list[ProjectionFinding] = []
    skipped_other_sources = 0
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                raw = json.loads(text)
            except json.JSONDecodeError as exc:
                errors.append(
                    _error_finding(f"invalid JSON: {exc}", line_no=line_no)
                )
                continue
            if not isinstance(raw, Mapping):
                errors.append(
                    _error_finding("row is not a JSON object", line_no=line_no)
                )
                continue
            actual_table = _row_source_table(raw)
            if actual_table is not None and actual_table != source_table:
                skipped_other_sources += 1
                continue
            try:
                rows.append(parse_row(raw, line_no=line_no, source_table=source_table))
            except ProfileProjectionError as exc:
                errors.append(
                    ProjectionFinding(
                        subject_id=exc.subject_id,
                        key=exc.key,
                        kind=FindingKind.ERROR,
                        detail=exc.message,
                        source_table=exc.source_table,
                        source_pk=exc.source_pk,
                        line_no=exc.line_no,
                    )
                )
    return rows, errors, skipped_other_sources


def group_by_subject(rows: Iterable[L0ProfileRow]) -> dict[str, list[L0ProfileRow]]:
    grouped: dict[str, list[L0ProfileRow]] = {}
    for row in rows:
        grouped.setdefault(row.subject_id, []).append(row)
    return grouped


def verify_readback(
    store: ProfileSnapshotStore, subject_id: str, expected: SubjectProjection
) -> dict[str, object]:
    """Re-read through ``get_profile`` and check values plus source fields."""

    current = store.get_profile(subject_id)
    if current is None:
        return {
            "ok": False,
            "version": None,
            "checked_entries": 0,
            "detail": "get_profile returned None after write",
        }

    checked = 0
    mismatches: list[str] = []
    for key, expected_value in expected.attributes.items():
        if not (
            isinstance(expected_value, Mapping)
            and expected_value.get("schema") == ENTRY_SCHEMA
        ):
            continue
        checked += 1
        actual_value = current.attributes.get(key)
        if not isinstance(actual_value, Mapping):
            mismatches.append(f"{key}: missing or not an object")
            continue
        for field in (
            "schema",
            "key",
            "value",
            "source_table",
            "source_pk",
            "updated_at",
        ):
            if field in expected_value and actual_value.get(field) != expected_value.get(field):
                mismatches.append(
                    f"{key}.{field}: expected {expected_value.get(field)!r}, "
                    f"got {actual_value.get(field)!r}"
                )

    return {
        "ok": not mismatches,
        "version": current.version,
        "checked_entries": checked,
        "mismatches": mismatches,
    }


def _finding_line(finding: ProjectionFinding) -> str:
    where = []
    if finding.category is not None:
        where.append(f"category={finding.category}")
    if finding.key is not None:
        where.append(f"key={finding.key}")
    if finding.source_table is not None:
        source = finding.source_table
        if finding.source_pk is not None:
            source += f"#{finding.source_pk}"
        where.append(f"source={source}")
    if finding.line_no is not None:
        where.append(f"line={finding.line_no}")
    location = " ".join(where)
    prefix = f"  {finding.kind.value:<9}"
    return f"{prefix} {location + ': ' if location else ''}{finding.detail}"


def _subject_dict(run: SubjectRun) -> dict[str, object]:
    projection = run.projection
    return {
        "subject_id": projection.subject_id,
        "base_version": projection.base_version,
        "new_version": projection.new_version,
        "changed": projection.changed,
        "snapshot_updated_at": projection.updated_at.isoformat().replace("+00:00", "Z"),
        "counts": projection.counts(),
        "findings": [finding.to_dict() for finding in projection.findings],
        "readback": run.readback,
    }


def run_projection(
    *,
    input_path: Path,
    db_path: Path,
    source_table: str,
    write: bool,
    verbose: bool,
) -> tuple[ProjectionReport, list[SubjectRun], dict[str, object]]:
    rows, load_errors, skipped_other_sources = load_rows(
        input_path, source_table=source_table
    )
    grouped = group_by_subject(rows)

    store: ProfileSnapshotStore
    if write:
        if db_path.exists():
            # Validate the existing target before SQLiteStore applies WAL,
            # creates tables or migrates. ReadOnlyProfileStore also recognises
            # a file with no tables as an empty target that --write may
            # initialise.
            read_only = ReadOnlyProfileStore(db_path)
            try:
                target_state = read_only.state
            finally:
                read_only.close()
        else:
            target_state = "created"
        store = SQLiteStore(db_path)
    elif db_path.exists():
        read_only = ReadOnlyProfileStore(db_path)
        store = read_only
        target_state = read_only.state
    else:
        store = EmptyProfileStore()
        target_state = "missing"

    runs: list[SubjectRun] = []
    runtime_errors: list[ProjectionFinding] = []
    try:
        for subject_id in sorted(grouped):
            subject_rows = grouped[subject_id]
            try:
                if write:
                    projection = apply_subject(store, subject_id, subject_rows)
                    readback = verify_readback(store, subject_id, projection)
                    runs.append(SubjectRun(projection=projection, readback=readback))
                else:
                    projection = plan_subject(store, subject_id, subject_rows)
                    runs.append(SubjectRun(projection=projection))
            except (CyreneError, sqlite3.Error) as exc:
                message = getattr(exc, "message", str(exc))
                runtime_errors.append(
                    _error_finding(
                        f"subject projection failed and was rolled back: {message}",
                        subject_id=subject_id,
                    )
                )
    finally:
        store.close()

    report = ProjectionReport(
        subjects=tuple(run.projection for run in runs),
        errors=tuple(load_errors) + tuple(runtime_errors),
    )
    meta: dict[str, object] = {
        "input": str(input_path),
        "db": str(db_path),
        "mode": "write" if write else "dry-run",
        "target_state": target_state,
        "source_table": source_table,
        "rows_total": len(rows) + len(load_errors) + skipped_other_sources,
        "rows_valid": len(rows),
        "rows_rejected": len(load_errors),
        "rows_skipped_other_sources": skipped_other_sources,
        "verbose": verbose,
    }
    return report, runs, meta


def _print_report(
    report: ProjectionReport,
    runs: list[SubjectRun],
    meta: Mapping[str, object],
    *,
    verbose: bool,
) -> None:
    print(
        f"L0 profile projection  mode={meta['mode']}  source={meta['source_table']} "
        f"target={meta['target_state']}  input={meta['input']}  db={meta['db']}"
    )
    print(
        f"rows: total={meta['rows_total']} valid={meta['rows_valid']} "
        f"rejected={meta['rows_rejected']} "
        f"skipped_other_sources={meta['rows_skipped_other_sources']}"
    )
    for finding in report.errors:
        print(_finding_line(finding))

    written = 0
    for run in runs:
        projection = run.projection
        counts = projection.counts()
        target = (
            f"v{projection.new_version}"
            if projection.new_version is not None
            else f"still v{projection.base_version}"
        )
        print(
            f"subject={projection.subject_id} base=v{projection.base_version} "
            f"-> {target} counts={counts}"
        )
        if projection.new_version is not None:
            written += 1
        for finding in projection.findings:
            if finding.kind is FindingKind.UNCHANGED and not verbose:
                continue
            print(_finding_line(finding))
        if run.readback is not None:
            readback = run.readback
            print(
                f"  readback v{readback.get('version')} "
                f"ok={readback.get('ok')} "
                f"checked_entries={readback.get('checked_entries')}"
            )
            mismatches = readback.get("mismatches")
            if isinstance(mismatches, list):
                for mismatch in mismatches:
                    print(f"  readback mismatch: {mismatch}")

    conflicts = sum(
        1
        for subject in report.subjects
        for finding in subject.findings
        if finding.kind is FindingKind.CONFLICT
    )
    print(
        f"summary: subjects={len(runs)} snapshots_{'written' if meta['mode'] == 'write' else 'planned'}="
        f"{written} conflicts={conflicts} errors={len(report.errors)}"
    )
    if meta["mode"] == "dry-run":
        print("dry-run: no snapshot written; add --write to apply")
    else:
        print("re-run the same input to confirm zero new versions")


def _report_json(
    report: ProjectionReport,
    runs: list[SubjectRun],
    meta: Mapping[str, object],
    exit_code: int,
) -> dict[str, object]:
    return {
        **meta,
        "subjects": [_subject_dict(run) for run in runs],
        "errors": [finding.to_dict() for finding in report.errors],
        "exit_code": exit_code,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Project normalized L0 profile JSONL into versioned profile snapshots "
            "(temporary SQLite only; default dry-run)."
        )
    )
    parser.add_argument("--input", required=True, type=Path, help="S3-22 JSONL input")
    parser.add_argument(
        "--db",
        required=True,
        type=Path,
        help=(
            "temporary SQLite database; --write refuses an existing target "
            "that is neither a Core database nor a file with no user schema "
            "objects"
        ),
    )
    parser.add_argument(
        "--source-table",
        default=DEFAULT_SOURCE_TABLE,
        help=f"only this source_table is accepted (default: {DEFAULT_SOURCE_TABLE})",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="apply the projection; without it the command only reads and plans",
    )
    parser.add_argument("--json", type=Path, default=None, help="write a JSON report")
    parser.add_argument(
        "--verbose", action="store_true", help="also print unchanged keys"
    )
    args = parser.parse_args(argv)

    if not args.input.exists():
        sys.stderr.write(f"input not found: {args.input}\n")
        return 2
    if not args.db.parent.exists():
        sys.stderr.write(f"database directory not found: {args.db.parent}\n")
        return 2

    try:
        report, runs, meta = run_projection(
            input_path=args.input,
            db_path=args.db,
            source_table=args.source_table,
            write=args.write,
            verbose=args.verbose,
        )
    except UnsupportedTargetSchema as exc:
        sys.stderr.write(f"unsupported target schema: {exc}\n")
        return 2
    except SchemaVersionError as exc:
        sys.stderr.write(f"unsupported target schema: {exc.message}\n")
        return 2
    except (CyreneError, OSError, sqlite3.Error, ValueError) as exc:
        message = getattr(exc, "message", str(exc))
        sys.stderr.write(f"projection failed: {message}\n")
        return 2

    exit_code = 1 if (report.has_conflicts or report.has_errors) else 0
    _print_report(report, runs, meta, verbose=args.verbose)

    if args.json is not None:
        try:
            args.json.write_text(
                json.dumps(_report_json(report, runs, meta, exit_code), ensure_ascii=False, indent=2)
                + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            sys.stderr.write(f"could not write JSON report: {exc}\n")
            return 2
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
