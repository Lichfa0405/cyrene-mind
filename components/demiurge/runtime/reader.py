"""Read-only CLI projection. Never initialize or migrate an archive on a query."""
import sqlite3
from contextlib import closing, contextmanager

from ..thinker.archive import Archive
from ..thinker.job_store import _ATTEMPT_COLS, _JOB_COLS, JobStore
from .synthetic import OWNER, check_state


class _ArchiveView:
    """Reuse the existing file checks and sanitized output without writer constructors."""

    _check = Archive._check

    def __init__(self, root):
        check_state(root)
        self.path = root / "thinker.db"
        self.owner = OWNER
        self.identity = self._check()

    @contextmanager
    def connect(self):
        if self._check() != self.identity:
            raise ValueError("archive changed")
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro",
                                     uri=True, timeout=0.5)) as db:
            db.execute("PRAGMA query_only=ON")
            if self._check() != self.identity:
                raise ValueError("archive changed")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables != {"thinker_runs", "thinker_jobs", "thinker_job_attempts"}:
                raise ValueError("unexpected demo schema")
            for table, cols in (("thinker_jobs", _JOB_COLS), ("thinker_job_attempts", _ATTEMPT_COLS)):
                if {r[1] for r in db.execute(f"PRAGMA table_info({table})")} != cols:
                    raise ValueError("unexpected columns")
            yield db


class Reader:
    """Expose only query methods from the component's fixed job store version."""

    _public = JobStore._public
    _row = JobStore._row
    list = JobStore.list
    stats = JobStore.stats

    def __init__(self, root):
        self.archive = _ArchiveView(root)
        self.owner = self.archive.owner

    def detail(self, job_id: str) -> dict:
        # Job and associated archive must come from the same read transaction.
        with self.archive.connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            job = self._public(db, self._row(db, job_id))
            result = None
            if job.get("run_id"):
                try:
                    result = _Snapshot(db, self.owner).read(job["run_id"])
                except KeyError:
                    # A run may not have been reserved yet.
                    pass
            return {**job, "result": result}


class _Snapshot:
    read = Archive.read

    def __init__(self, db, owner):
        self.db = db
        self.owner = owner

    @contextmanager
    def connect(self):
        yield self.db
