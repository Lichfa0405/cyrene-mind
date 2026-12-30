"""Read-only aggregate adapter for Matrix.

Only fixed, parameterized aggregate queries are defined here.  Request data is
never interpolated into SQL, paths are fixed by startup configuration, and no
content columns are ever selected.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import hashlib
import json
import os
import socket
import sqlite3
import time


if __package__:
    from . import dispatch_view
else:
    import dispatch_view


class DataSourceUnavailable(RuntimeError):
    def __init__(self, source: str):
        super().__init__(source)
        self.source = source


def _exact_text(field):
    # Field names are compile-time identifiers supplied only by fixed queries,
    # never request data. Prevent legacy NOCASE/numeric-affinity matches.
    return f"typeof({field})='text' AND {field} COLLATE BINARY=? COLLATE BINARY"


def _job_state(value):
    return value if value in ("accepted", "queued", "running", "cancelling", "completed",
                              "insufficient", "failed", "timed_out", "interrupted",
                              "cancelled", "review") else "unknown"


def _iso(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value)).astimezone().isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return None
    return str(value)


class MatrixAggregator:
    """Read-only aggregator over the authorized production databases."""

    def __init__(self, db_dir, prod_config, *, deploy_commit_file=None,
                 memory_host="127.0.0.1", memory_port=8765,
                 build_commit="unknown", started_at=None, listen_host="127.0.0.1",
                 listen_port=18766):
        self.db_dir = Path(db_dir)
        self.prod_config = Path(prod_config).absolute()
        self.deploy_commit_file = Path(deploy_commit_file) if deploy_commit_file else None
        self.memory_host = memory_host
        self.memory_port = int(memory_port)
        self.build_commit = build_commit
        self.started_at = started_at or time.time()
        self.listen_host = listen_host
        self.listen_port = int(listen_port)
        try:
            settings = json.loads(self.prod_config.read_text(encoding="utf-8"))
        except Exception:
            raise ValueError("production configuration is unavailable")
        if not isinstance(settings, dict):
            raise ValueError("production configuration is invalid")
        owner = settings.get("owner_user_id")
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("owner_user_id is missing")
        # Match Memory standalone_app.py exactly:
        #   subject = settings.get("subject_id", "local")
        # - missing key => "local" (host default, never fall back to owner)
        # - present but empty / null / non-string => invalid mapping; Core
        #   must return unavailable rather than guessing another subject.
        raw_subject = settings.get("subject_id", "local")
        if isinstance(raw_subject, str) and raw_subject.strip():
            self.subject = raw_subject
            self.subject_error = None
        else:
            self.subject = None
            self.subject_error = "subject_mapping_invalid"
        self.owner = owner
        self.dispatch_configured = "matrix_dispatch" in settings
        self.dispatch_scope = settings.get("matrix_dispatch")
        self.dispatch_key = os.urandom(32)
        self.dispatch_demo = settings.get("matrix_dispatch_demo") is True
        self.work_demo = settings.get("matrix_work_demo") is True
        self.reflection_demo = settings.get("matrix_reflection_demo") is True
        self.thinker_demo = settings.get("matrix_thinker_demo") is True
        # Project pilot ownership needs an explicit namespace binding. Without
        # it, account names alone are ambiguous across namespaces and we must
        # return unavailable rather than expose global pilot counts.
        pilot_ns = os.environ.get("MATRIX_PILOT_OWNER_NAMESPACE") or settings.get("pilot_owner_namespace")
        if pilot_ns is not None and (not isinstance(pilot_ns, str) or not pilot_ns.strip()):
            raise ValueError("pilot_owner_namespace is invalid")
        self.pilot_owner_namespace = pilot_ns.strip() if isinstance(pilot_ns, str) else None

    def _connect(self, filename, source):
        path = (self.db_dir / filename).resolve()
        if not path.is_file():
            raise DataSourceUnavailable(source)
        try:
            conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2.0)
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute("PRAGMA foreign_keys=ON")
            return conn
        except Exception:
            raise DataSourceUnavailable(source) from None

    @staticmethod
    def _scalar(conn, sql, args=()):
        row = conn.execute(sql, args).fetchone()
        return row[0] if row else None

    def _memory_source(self):
        conn = self._connect("cyrene_memory.db", "memory")
        try:
            owner = self.owner
            def count(table):
                return int(self._scalar(conn, f"SELECT COUNT(*) FROM {table} WHERE " + _exact_text("user_id"), (owner,)) or 0)
            def latest(table, col):
                return _iso(self._scalar(conn, f"SELECT MAX({col}) FROM {table} WHERE " + _exact_text("user_id"), (owner,)))
            layers = {
                "l0": count("l0_profile"),
                "l1": count("l1_working"),
                "l2": count("l2_events"),
                "relationship": count("relationship_state"),
            }
            # Explicitly scoped: embeddings have no user_id of their own.  Count
            # only rows whose referenced record belongs to the authorized owner.
            embed_sql = f"""
                SELECT COUNT(*) FROM embeddings e
                WHERE (typeof(e.record_type)='text' AND e.record_type COLLATE BINARY = 'event' AND EXISTS (
                         SELECT 1 FROM event_stream s WHERE typeof(e.record_id)='integer'
                         AND typeof(s.id)='integer' AND s.id = e.record_id AND {_exact_text('s.user_id')}))
                   OR (typeof(e.record_type)='text' AND e.record_type COLLATE BINARY = 'l0' AND EXISTS (
                         SELECT 1 FROM l0_profile s WHERE typeof(e.record_id)='integer'
                         AND typeof(s.id)='integer' AND s.id = e.record_id AND {_exact_text('s.user_id')}))
                   OR (typeof(e.record_type)='text' AND e.record_type COLLATE BINARY = 'l1' AND EXISTS (
                         SELECT 1 FROM l1_working s WHERE typeof(e.record_id)='integer'
                         AND typeof(s.id)='integer' AND s.id = e.record_id AND {_exact_text('s.user_id')}))
                   OR (typeof(e.record_type)='text' AND e.record_type COLLATE BINARY = 'l2' AND EXISTS (
                         SELECT 1 FROM l2_events s WHERE typeof(e.record_id)='integer'
                         AND typeof(s.id)='integer' AND s.id = e.record_id AND {_exact_text('s.user_id')}))
            """
            embeddings = int(self._scalar(conn, embed_sql, (owner, owner, owner, owner)) or 0)
            latest_embedding = _iso(self._scalar(
                conn,
                "SELECT MAX(e.updated_at) FROM embeddings e WHERE " + embed_sql.split("WHERE", 1)[1],
                (owner, owner, owner, owner),
            ))
            streams = {
                "events": count("event_stream"),
                "raw_logs": count("raw_logs"),
                "auto_facts": count("auto_facts"),
                "embeddings": embeddings,
            }
            # auto_facts global UNIQUE(kind,value) allows another subject to
            # update last_seen, hits, surface and event_id without replacing the
            # original owner. Only the original first_seen is safe to count
            # as an owner-associated time. Old schemas may omit it.
            fact_columns = {row[1] for row in conn.execute("PRAGMA table_info(auto_facts)")}
            latest_fact = latest("auto_facts", "first_seen") if "first_seen" in fact_columns else None
            latest_updates = {
                "events": latest("event_stream", "created_at"),
                "l0": latest("l0_profile", "updated_at"),
                "l1": latest("l1_working", "updated_at"),
                "l2": latest("l2_events", "created_at"),
                "relationship": latest("relationship_state", "updated_at"),
                "tasks": latest("tasks", "updated_at"),
                "raw_logs": latest("raw_logs", "created_at"),
                "auto_facts": latest_fact,
                "embeddings": latest_embedding,
            }
            # Layers_total intentionally excludes event stream/raw/auto facts so
            # different layers are never double-counted.
            return {
                "layers": {**layers, "layers_total": layers["l0"] + layers["l1"] + layers["l2"]},
                "streams": streams,
                "latest_updates": latest_updates,
            }
        except DataSourceUnavailable:
            raise
        except Exception:
            raise DataSourceUnavailable("memory") from None
        finally:
            conn.close()

    def _tasks_source(self):
        conn = self._connect("cyrene_memory.db", "memory")
        try:
            rows = conn.execute(
                "SELECT status, COUNT(*) FROM tasks WHERE " + _exact_text("user_id") + " GROUP BY status COLLATE BINARY",
                (self.owner,),
            ).fetchall()
            out = {"active": 0, "paused": 0, "done": 0, "other": 0}
            for status, amount in rows:
                key = status if status in ("active", "paused", "done") else "other"
                out[key] += int(amount)
            out["total"] = sum(v for k, v in out.items() if k != "total")
            out["latest_update"] = _iso(self._scalar(
                conn, "SELECT MAX(updated_at) FROM tasks WHERE " + _exact_text("user_id"), (self.owner,)))
            return out
        except DataSourceUnavailable:
            raise
        except Exception:
            raise DataSourceUnavailable("memory") from None
        finally:
            conn.close()

    def _reflection_source(self):
        conn = self._connect("cyrene_memory.db", "memory")
        try:
            owner = self.owner
            rows = conn.execute(
                "SELECT state, COUNT(*) FROM reflection_batches WHERE " + _exact_text("user_id") + " GROUP BY state",
                (owner,)).fetchall()
            states = {str(k): int(v) for k, v in rows}
            reflection = {
                "total": sum(states.values()),
                "states": states,
                "mode": self._scalar(conn, "SELECT mode FROM reflection_control WHERE " + _exact_text("owner") + " LIMIT 1", (owner,)),
                "active_work": int(self._scalar(conn, "SELECT COUNT(*) FROM reflection_work WHERE " + _exact_text("owner"), (owner,)) or 0),
                "latest_update": _iso(self._scalar(
                    conn, "SELECT MAX(updated_at) FROM reflection_batches WHERE " + _exact_text("user_id"), (owner,))),
            }
            arch_rows = conn.execute(
                "SELECT state, COUNT(*) FROM archive_batches WHERE " + _exact_text("user_id") + " GROUP BY state",
                (owner,)).fetchall()
            archive_states = {str(k): int(v) for k, v in arch_rows}
            archives = {
                "total": sum(archive_states.values()),
                "states": archive_states,
                "latest_update": _iso(self._scalar(
                    conn, "SELECT MAX(created_at) FROM archive_batches WHERE " + _exact_text("user_id"), (owner,))),
            }
            return reflection, archives
        except DataSourceUnavailable:
            raise
        except Exception:
            raise DataSourceUnavailable("memory") from None
        finally:
            conn.close()

    def _core_source(self):
        if self.subject is None:
            raise DataSourceUnavailable("core")
        conn = self._connect("core.db", "core")
        try:
            subject = self.subject
            def grouped(sql):
                return {str(k): int(v) for k, v in conn.execute(sql, (subject,)).fetchall()}
            memory_kinds = grouped("SELECT kind, COUNT(*) FROM memories WHERE " + _exact_text("subject_id") + " GROUP BY kind")
            event_kinds = grouped("SELECT kind, COUNT(*) FROM events WHERE " + _exact_text("subject_id") + " GROUP BY kind")
            memories = sum(memory_kinds.values())
            events = sum(event_kinds.values())
            confirmed = int(self._scalar(
                conn,
                "SELECT COUNT(*) FROM memories WHERE " + _exact_text("subject_id") + " AND kind = 'prospective' "
                "AND json_extract(COALESCE(metadata_json, '{}'), '$.confirmation') = 'explicit'",
                (subject,)) or 0)
            return {
                "available": True,
                "memories": memories,
                "memory_kinds": memory_kinds,
                "events": events,
                "event_kinds": event_kinds,
                "latest_memory": _iso(self._scalar(
                    conn, "SELECT MAX(created_at) FROM memories WHERE " + _exact_text("subject_id"), (subject,))),
                "latest_event": _iso(self._scalar(
                    conn, "SELECT MAX(created_at) FROM events WHERE " + _exact_text("subject_id"), (subject,))),
                "commitments": {"confirmed": confirmed, "available": True},
            }
        except DataSourceUnavailable:
            raise
        except Exception:
            raise DataSourceUnavailable("core") from None
        finally:
            conn.close()

    def dispatch_activity(self):
        try:
            return dispatch_view.activity(self)
        except Exception:
            raise DataSourceUnavailable("dispatch") from None

    def reflection_activity(self):
        """Owner-scoped metadata only. A persisted control is not a worker heartbeat."""
        def check_owner():
            if json.loads(self.prod_config.read_text(encoding="utf-8")).get("owner_user_id") != self.owner:
                raise DataSourceUnavailable("reflection")

        def label(value, allowed):
            return value if value in allowed else "other"

        def stamp(value):
            return _iso(value) if type(value) in (float, int) else None

        states = ("pending", "reserved", "dispatched", "candidate_stored", "no_change",
                  "insufficient", "unknown", "discarded", "held", "failed_undispatched",
                  "cancelled", "abandoned")
        reviews = ("pending", "hold", "deferred", "accepted_for_followup", "rejected", "superseded")
        categories = ("preference", "fact", "duplicate_or_contradiction", "stale_info",
                      "unfinished_item", "relationship_change", "stage_experience",
                      "self_behavior", "answer_quality")
        expected = {"reflection_auto_meta", "reflection_auto_control", "reflection_auto_batches",
                    "reflection_auto_candidates", "reflection_auto_review_history"}
        conn = self._connect("cyrene_memory.db", "reflection")
        try:
            check_owner()
            conn.execute("BEGIN")
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'reflection_auto_%'")}
            data = {"ok": True, "read_only": True, "generated_at": _iso(time.time()),
                    "demo": self.reflection_demo, "status": "uninitialized"}
            if tables & expected:
                if not expected <= tables or conn.execute(
                    "SELECT schema_version, singleton FROM reflection_auto_meta"
                ).fetchall() != [(1, 1)]:
                    raise DataSourceUnavailable("reflection")
                where = _exact_text("owner")
                owner = (self.owner,)
                ctrl = conn.execute(
                    "SELECT state,last_success_at,last_failure_at FROM reflection_auto_control WHERE "
                    + where, owner).fetchone()
                if ctrl:
                    groups = conn.execute(
                        "SELECT review_status,risk,category,COUNT(*) FROM reflection_auto_candidates "
                        "WHERE " + where + " GROUP BY review_status COLLATE BINARY,"
                        "risk COLLATE BINARY,category COLLATE BINARY", owner)
                    counts = {}
                    for review, risk, category, n in groups:
                        key = (label(review, reviews), label(risk, ("low", "medium", "high")),
                               label(category, categories))
                        counts[key] = counts.get(key, 0) + n
                    batches = conn.execute(
                        "SELECT state,created_at,settled_at,model_calls FROM reflection_auto_batches "
                        "WHERE " + where + " ORDER BY created_at DESC,generation DESC LIMIT 30", owner)
                    data.update(
                        status="available", control=label(ctrl[0], ("stopped", "running", "paused")),
                        last_success=stamp(ctrl[1]), last_failure=stamp(ctrl[2]),
                        batch_total=self._scalar(conn, "SELECT COUNT(*) FROM reflection_auto_batches WHERE "
                                                 + where, owner),
                        groups=[{"review": r, "risk": k, "category": c, "count": n}
                                for (r, k, c), n in counts.items()],
                        batches=[{"state": label(s, states), "created": stamp(t), "settled": stamp(end),
                                  "calls": calls if type(calls) is int and calls in (0, 1) else None}
                                 for s, t, end, calls in batches],
                    )
            check_owner()
            return data
        except (OSError, ValueError, sqlite3.Error, AttributeError):
            raise DataSourceUnavailable("reflection") from None
        finally:
            conn.close()

    def thinker_activity(self):
        """A bounded snapshot of scheduler metadata. Never select payloads or run details."""
        def check_owner():
            settings = json.loads(self.prod_config.read_text(encoding="utf-8"))
            if settings.get("owner_user_id") != self.owner:
                raise DataSourceUnavailable("thinker")

        def stamp(value):
            return _iso(value) if type(value) in (float, int) else None

        conn = self._connect("thinker.db", "thinker")
        try:
            check_owner()
            conn.execute("BEGIN")
            counts = {}
            for status, count in conn.execute(
                    "SELECT status,COUNT(*) FROM thinker_jobs WHERE " + _exact_text("owner") +
                    " GROUP BY status COLLATE BINARY", (self.owner,)):
                key = _job_state(status)
                counts[key] = counts.get(key, 0) + count
            rows = conn.execute("""
                SELECT job_id,source,job_type,status,created_at,started_at,completed_at,recovery_reason
                FROM thinker_jobs WHERE """ + _exact_text("owner") + """
                ORDER BY CASE WHEN status IN ('running','cancelling') THEN 0
                              WHEN status='queued' THEN 1 ELSE 2 END,
                         CASE WHEN status='queued' THEN priority END DESC,
                         CASE WHEN status='queued' THEN created_at END,
                         CASE WHEN status!='queued' THEN created_at END DESC,
                         job_id COLLATE BINARY LIMIT 50""", (self.owner,))
            items = []
            for key, source, kind, state, created, started, ended, reason in rows:
                if not isinstance(key, str) or not key:
                    raise DataSourceUnavailable("thinker")
                # Attempts have no owner. Bind them through the exact job key;
                # only resolve a run when its own owner independently matches.
                attempts = conn.execute("""
                    SELECT a.attempt_no,a.status,a.started_at,a.completed_at,r.status
                    FROM thinker_job_attempts a
                    LEFT JOIN thinker_runs r ON r.run_id COLLATE BINARY=a.run_id
                        AND typeof(r.run_id)='text' AND typeof(a.run_id)='text'
                        AND """ + _exact_text("r.owner") + """
                    WHERE """ + _exact_text("a.job_id") + """
                    ORDER BY a.attempt_no DESC LIMIT 6""", (self.owner, key)).fetchall()
                items.append({
                    "label": hashlib.sha256(key.encode()).hexdigest()[:10],
                    "source": source if source in ("panel", "schedule", "reflection") else "other",
                    "kind": kind if kind in ("think", "probe", "reflection") else "other",
                    "status": _job_state(state),
                    "created": stamp(created), "started": stamp(started), "ended": stamp(ended),
                    "reason": reason if reason in (
                        "dispatch_result_unknown", "lease_expired_before_dispatch",
                        "cancelled_after_lease_expiry", "human_confirmed_retry", "reconciled_archive"
                    ) else None,
                    "older_attempts": len(attempts) > 5,
                    "attempts": [
                        {"number": n if type(n) is int and n > 0 else None,
                         "status": _job_state(s), "started": stamp(t0), "ended": stamp(t1),
                         "archive": _job_state(run) if run is not None else None}
                        for n, s, t0, t1, run in attempts[:5]
                    ]
                })
            check_owner()
            return {"ok": True, "read_only": True, "generated_at": _iso(time.time()),
                    "demo": self.thinker_demo, "counts": counts, "items": items}
        except Exception:
            raise DataSourceUnavailable("thinker") from None
        finally:
            conn.close()

    def _thinker_source(self):
        conn = self._connect("thinker.db", "thinker")
        try:
            owner = self.owner
            jobs = int(self._scalar(conn, "SELECT COUNT(*) FROM thinker_jobs WHERE typeof(owner)='text' AND owner COLLATE BINARY = ?", (owner,)) or 0)
            runs = int(self._scalar(conn, "SELECT COUNT(*) FROM thinker_runs WHERE typeof(owner)='text' AND owner COLLATE BINARY = ?", (owner,)) or 0)
            attempts = int(self._scalar(conn, """
                SELECT COUNT(*) FROM thinker_job_attempts a
                JOIN thinker_jobs j ON j.job_id COLLATE BINARY = a.job_id AND typeof(a.job_id)='text' AND typeof(j.job_id)='text'
                WHERE typeof(j.owner)='text' AND j.owner COLLATE BINARY = ?
            """, (owner,)) or 0)
            states = {}
            for key, count in conn.execute(
                    "SELECT status, COUNT(*) FROM thinker_jobs WHERE " + _exact_text("owner") +
                    " GROUP BY status COLLATE BINARY", (owner,)):
                state = _job_state(key)
                states[state] = states.get(state, 0) + count
            latest = self._scalar(
                conn, "SELECT MAX(created_at) FROM thinker_runs WHERE typeof(owner)='text' AND owner COLLATE BINARY = ?", (owner,))
            if latest is None:
                latest = self._scalar(
                    conn, "SELECT MAX(created_at) FROM thinker_jobs WHERE typeof(owner)='text' AND owner COLLATE BINARY = ?", (owner,))
            return {
                "available": True,
                "jobs": jobs,
                "archive_count": runs,
                "attempts": attempts,
                "job_states": states,
                "latest_update": _iso(latest),
            }
        except DataSourceUnavailable:
            raise
        except Exception:
            raise DataSourceUnavailable("thinker") from None
        finally:
            conn.close()

    @staticmethod
    def _project_state(status, reason=None):
        return {
            "available": status == "ok",
            "status": status,
            "source": "pilot_canary",
            "projects": None,
            "state_versions": None,
            "reason": reason,
        }

    def _projects_source(self):
        # The pilot database stores projects under (owner_namespace,
        # owner_account) and state versions under writer_binding_id. Counts are
        # only exposed when the owner namespace is explicitly authorized and
        # every counted version can be tied to an owner binding in the same
        # project. Missing/ambiguous ownership => unavailable, never global totals.
        namespace = self.pilot_owner_namespace
        if not namespace:
            return self._project_state("not_configured", "not_configured")
        try:
            conn = self._connect("pilot_projects_qq_canary.db", "projects")
            try:
                tables = {row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()}
                if not {"projects", "state_versions", "binding_events"}.issubset(tables):
                    return self._project_state("unavailable", "schema_unconfirmed")
                pcols = {row[1] for row in conn.execute("PRAGMA table_info(projects)").fetchall()}
                svcols = {row[1] for row in conn.execute("PRAGMA table_info(state_versions)").fetchall()}
                bcols = {row[1] for row in conn.execute("PRAGMA table_info(binding_events)").fetchall()}
                if not {"project_key", "owner_namespace", "owner_account"}.issubset(pcols):
                    return self._project_state("unavailable", "schema_unconfirmed")
                if not {"project_key", "writer_binding_id"}.issubset(svcols):
                    return self._project_state("unavailable", "schema_unconfirmed")
                if not {"binding_id", "namespace", "account", "project_key"}.issubset(bcols):
                    return self._project_state("unavailable", "schema_unconfirmed")
                # Attribute a version only to a unique project and writer binding.
                # Never return project keys, writer identities, labels or progress.
                projects, versions, covered = conn.execute("""
                    WITH owned AS (
                        SELECT project_key COLLATE BINARY AS key
                        FROM projects
                        WHERE typeof(project_key)='text' AND length(project_key)>0
                        GROUP BY project_key COLLATE BINARY
                        HAVING count(*)=1 AND """ + _exact_text("owner_namespace") + """
                           AND """ + _exact_text("owner_account") + """
                    ), writers AS (
                        SELECT binding_id COLLATE BINARY AS id, project_key COLLATE BINARY AS key
                        FROM binding_events
                        WHERE typeof(binding_id)='text' AND length(binding_id)>0
                        GROUP BY binding_id COLLATE BINARY
                        HAVING count(*)=1 AND typeof(project_key)='text'
                           AND """ + _exact_text("namespace") + """ AND """ + _exact_text("account") + """
                    ), verified AS (
                        SELECT w.key AS key, count(*) AS n FROM writers w
                        JOIN state_versions sv ON w.id=sv.writer_binding_id COLLATE BINARY
                           AND w.key=sv.project_key COLLATE BINARY
                        WHERE typeof(sv.writer_binding_id)='text' AND typeof(sv.project_key)='text'
                        GROUP BY w.key COLLATE BINARY
                    )
                    SELECT count(*),coalesce(sum(v.n),0),count(v.n)
                    FROM owned p LEFT JOIN verified v ON p.key=v.key COLLATE BINARY
                """, (namespace, self.owner, namespace, self.owner)).fetchone()
                return {"available": True, "status": "ok", "source": "pilot_canary",
                        "projects": projects, "state_versions": versions, "with_versions": covered}
            finally:
                conn.close()
        except DataSourceUnavailable:
            return self._project_state("unavailable", "source_unavailable")
        except Exception:
            return self._project_state("unavailable", "source_unavailable")

    def _tcp_up(self, host, port):
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return True
        except OSError:
            return False

    @staticmethod
    def _process_running(executable_name, subcommand):
        # Read only argv from /proc; never expose PIDs or arguments.
        try:
            for item in Path("/proc").iterdir():
                if not item.name.isdigit():
                    continue
                try:
                    raw = (item / "cmdline").read_bytes().split(b"\0")
                    args = [x.decode("utf-8", "ignore") for x in raw if x]
                except OSError:
                    continue
                if any(Path(arg).name == executable_name for arg in args) and subcommand in args:
                    return True
        except OSError:
            pass
        return False

    def _runtime_source(self):
        memory_up = self._tcp_up(self.memory_host, self.memory_port)
        # AstrBot's production command is `astrbot run`; require exact argv
        # tokens so shell text mentioning those words is not a false positive.
        astrbot_up = self._process_running("astrbot", "run")
        deployed = None
        if self.deploy_commit_file and self.deploy_commit_file.is_file():
            try:
                deployed = self.deploy_commit_file.read_text(encoding="utf-8").strip() or None
            except OSError:
                deployed = None
        data_sources = {}
        for name, filename in (("memory", "cyrene_memory.db"), ("core", "core.db"), ("thinker", "thinker.db")):
            p = (self.db_dir / filename)
            data_sources[name] = "ok" if p.is_file() else "unavailable"
        return {
            "matrix": {
                "status": "up",
                "commit": self.build_commit,
                "started_at": _iso(self.started_at),
                "uptime_seconds": max(0, int(time.time() - self.started_at)),
                "listen": f"{self.listen_host}:{self.listen_port}",
            },
            "memory_standalone": {"status": "up" if memory_up else "down", "endpoint": f"{self.memory_host}:{self.memory_port}"},
            "astrbot": {"status": "up" if astrbot_up else "down"},
            "data": {"read_only": True, "databases": data_sources},
            "deployed_commit": deployed,
            "thinker_review_preserved": True,
        }

    def health(self):
        memory_ok = True
        try:
            self._memory_source()
        except DataSourceUnavailable:
            memory_ok = False
        optional = {}
        for name, fn in (("core", self._core_source), ("thinker", self._thinker_source)):
            try:
                fn()
                optional[name] = "ok"
            except DataSourceUnavailable:
                optional[name] = "unavailable"
        # Status vocabulary: ok | not_configured | unavailable.
        # Unconfigured optional modules do not degrade the deployment.
        optional["projects"] = self._projects_source().get("status", "unavailable")
        sources = {"memory": "ok" if memory_ok else "unavailable", **optional}
        return {
            "ok": memory_ok,
            "demo": False,
            "degraded": any(v == "unavailable" for v in sources.values()),
            "generated_at": _iso(time.time()),
            "read_only": True,
            "sources": sources,
        }

    def memory(self):
        mem = self._memory_source()
        return {"ok": True, "demo": False, "generated_at": _iso(time.time()), "memory": mem}

    def tasks_summary(self):
        return {
            "ok": True,
            "demo": False,
            "generated_at": _iso(time.time()),
            "tasks": self._tasks_source(),
            "projects": self._projects_source(),
        }

    def reflection_summary(self):
        reflection, archives = self._reflection_source()
        return {
            "ok": True,
            "demo": False,
            "generated_at": _iso(time.time()),
            "reflection": reflection,
            "archives": archives,
        }

    def runtime(self):
        return {
            "ok": True,
            "demo": False,
            "generated_at": _iso(time.time()),
            "runtime": self._runtime_source(),
        }

    def overview(self):
        memory = self._memory_source()
        tasks = self._tasks_source()
        reflection, archives = self._reflection_source()
        unavailable = []
        try:
            core = self._core_source()
            commitments = core.pop("commitments")
        except DataSourceUnavailable:
            core = {"available": False, "memories": None, "memory_kinds": {}, "events": None,
                    "event_kinds": {}, "latest_memory": None, "latest_event": None}
            commitments = {"confirmed": None, "available": False}
            unavailable.append("core")
        try:
            thinker = self._thinker_source()
        except DataSourceUnavailable:
            thinker = {"jobs": None, "archive_count": None, "attempts": None, "job_states": {}, "latest_update": None, "available": False}
            unavailable.append("thinker")
        projects = self._projects_source()
        if projects.get("status") == "unavailable":
            unavailable.append("projects")
        runtime = self._runtime_source()
        return {
            "ok": True,
            "demo": False,
            "generated_at": _iso(time.time()),
            "stale": False,
            "degraded": bool(unavailable),
            "unavailable": unavailable,
            "memory": memory,
            "tasks": tasks,
            "work_demo": self.work_demo,
            "reflection": reflection,
            "archives": archives,
            "core": core,
            "commitments": commitments,
            "thinker": thinker,
            "projects": projects,
            "runtime": runtime,
        }
