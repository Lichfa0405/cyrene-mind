"""Build a NEW, synthetic Matrix-02C sandbox; never read any installed data.

Run from repository root:
    python3 apps/matrix/docs/make_memory_demo.py /tmp/matrix-demo-new
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

OWNER = "demo-owner"
OTHER = "demo-other"

# The relevant projection of Memory's published schema at 183e52b.
MEM_SQL = """
CREATE TABLE l0_profile(id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, category TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, confidence REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE l1_working(id INTEGER PRIMARY KEY,user_id TEXT NOT NULL,key TEXT NOT NULL,value TEXT NOT NULL,updated_at REAL);
CREATE TABLE l2_events(id INTEGER PRIMARY KEY,user_id TEXT NOT NULL,event_time REAL,content TEXT NOT NULL,entities TEXT,tags TEXT,sentiment TEXT,importance REAL,created_at REAL NOT NULL,emotion_note TEXT);
CREATE TABLE raw_logs(id INTEGER PRIMARY KEY,user_id TEXT NOT NULL,role TEXT NOT NULL,content TEXT NOT NULL,created_at REAL NOT NULL,expires_at REAL,is_reflected INTEGER);
CREATE TABLE event_stream(id INTEGER PRIMARY KEY,session TEXT,user_id TEXT,kind TEXT,role TEXT NOT NULL,content TEXT NOT NULL,sha256 TEXT,ref TEXT,source TEXT,created_at REAL NOT NULL);
CREATE TABLE auto_facts(id INTEGER PRIMARY KEY,kind TEXT NOT NULL,value TEXT NOT NULL,surface TEXT,session TEXT,user_id TEXT,role TEXT,event_id INTEGER,hits INTEGER,first_seen REAL NOT NULL,last_seen REAL NOT NULL);
CREATE TABLE tasks(id INTEGER PRIMARY KEY,user_id TEXT NOT NULL,title TEXT NOT NULL,status TEXT,summary TEXT,created_at REAL,updated_at REAL);
CREATE TABLE relationship_state(user_id TEXT PRIMARY KEY,stage TEXT,recent_mood TEXT,updated_at REAL);
CREATE TABLE embeddings(record_id INTEGER,record_type TEXT,updated_at REAL);
CREATE TABLE reflection_batches(batch_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,raw_ids TEXT NOT NULL,content_hash TEXT NOT NULL,state TEXT NOT NULL,error TEXT,created_at REAL NOT NULL,updated_at REAL NOT NULL);
CREATE TABLE reflection_raw_event_links(raw_id INTEGER PRIMARY KEY,event_id INTEGER NOT NULL UNIQUE,owner TEXT NOT NULL,raw_sha256 TEXT NOT NULL,event_sha256 TEXT NOT NULL);
CREATE TABLE reflection_work(owner TEXT NOT NULL,request_id TEXT NOT NULL,mode TEXT NOT NULL,epoch INTEGER NOT NULL,token TEXT UNIQUE NOT NULL,expires_at REAL NOT NULL,manifest TEXT NOT NULL,raw_ids TEXT NOT NULL,event_ids TEXT NOT NULL,state TEXT NOT NULL,hold_reason TEXT,PRIMARY KEY(owner,request_id));
CREATE TABLE reflection_control(owner TEXT PRIMARY KEY,mode TEXT NOT NULL,epoch INTEGER NOT NULL,last_now REAL NOT NULL,migration_error TEXT,configured INTEGER NOT NULL);
CREATE TABLE archive_batches(archive_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,source_kind TEXT NOT NULL,source_ids TEXT NOT NULL,payload_sha256 TEXT NOT NULL,zip_path TEXT NOT NULL,state TEXT NOT NULL,created_at REAL NOT NULL,committed_at REAL);
"""
CORE_SQL = """
CREATE TABLE memories(id INTEGER PRIMARY KEY,subject_id TEXT,kind TEXT,created_at TEXT,metadata_json TEXT);
CREATE TABLE events(id INTEGER PRIMARY KEY,subject_id TEXT,kind TEXT,created_at TEXT);
"""
THINK_SQL = """
CREATE TABLE thinker_jobs(job_id TEXT PRIMARY KEY,owner TEXT COLLATE NOCASE,status TEXT,
 created_at REAL,source TEXT,job_type TEXT,started_at REAL,completed_at REAL,recovery_reason TEXT,payload TEXT,priority INTEGER DEFAULT 0);
CREATE TABLE thinker_runs(run_id TEXT PRIMARY KEY,owner TEXT COLLATE NOCASE,created_at TEXT,status TEXT,details TEXT);
CREATE TABLE thinker_job_attempts(job_id TEXT,attempt_no INTEGER,run_id TEXT,status TEXT,
 started_at REAL,completed_at REAL,token TEXT,PRIMARY KEY(job_id,attempt_no));
"""


def add_activity(db, now):
    for i, status in enumerate(("running", "queued", "completed", "review", "insufficient",
                                "failed", "interrupted", "cancelled", "timed_out")):
        key = f"demo-job-{i}"
        created = now - 120*i - 20
        t0 = None if status == "queued" else created + 3
        end = None if status in ("queued", "running") else created + 18
        reason = {"review": "dispatch_result_unknown", "interrupted": "lease_expired_before_dispatch"}
        db.execute("INSERT INTO thinker_jobs VALUES(?,?,?,?,?,?,?,?,?,?,0)",
                   (key, OWNER, status, created, "panel", "think", t0, end, reason.get(status,""), "PRIVATE"))
        if t0 is None:
            continue
        for n, state in enumerate(["interrupted", status] if status == "completed" else [status], 1):
            run = f"demo-run-{i}-{n}"
            db.execute("INSERT INTO thinker_job_attempts VALUES(?,?,?,?,?,?,?)",
                       (key, n, run, state, t0 + (n-1)*6, t0+5 if state != status else end, "PRIVATE"))
            db.execute("INSERT INTO thinker_runs VALUES(?,?,?,?,?)",
                       (run, OWNER, datetime.fromtimestamp(t0, UTC).isoformat(),
                        "interrupted" if state == "review" else state, "PRIVATE"))


def _source_sha256(row, fields):
    payload = {key: row[key] for key in fields}
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _create_empty(path, ddl):
    with sqlite3.connect(path) as db:
        db.executescript(ddl)


def add_reflection(db, now):
    """Only the projected columns plus forbidden sentinels; never run on an existing DB."""
    db.executescript("""
        CREATE TABLE reflection_auto_meta(schema_version INTEGER,singleton INTEGER);
        INSERT INTO reflection_auto_meta VALUES(1,1);
        CREATE TABLE reflection_auto_control(owner TEXT COLLATE NOCASE,state TEXT,last_success_at REAL,last_failure_at REAL);
        CREATE TABLE reflection_auto_batches(owner TEXT COLLATE NOCASE,generation INTEGER,state TEXT,
            created_at REAL,settled_at REAL,model_calls INTEGER,reason TEXT);
        CREATE TABLE reflection_auto_candidates(owner TEXT COLLATE NOCASE,category TEXT,risk TEXT,
            review_status TEXT,suggestion TEXT,evidence_quotes TEXT);
        CREATE TABLE reflection_auto_review_history(note TEXT);
    """)
    db.execute("INSERT INTO reflection_auto_control VALUES(?,?,?,?)", (OWNER, "stopped", now-90, now-86400))
    for i, state in enumerate(("candidate_stored", "no_change", "insufficient", "held", "candidate_stored")):
        end = now - 90 - 28800 * i
        db.execute("INSERT INTO reflection_auto_batches VALUES(?,?,?,?,?,?,?)",
                   (OWNER, 5-i, state, end-12, end, 1, "private-sentinel"))
    for category, risk, status, count in (
        ("preference", "low", "pending", 4), ("relationship_change", "high", "hold", 2),
        ("unfinished_item", "low", "accepted_for_followup", 3), ("fact", "medium", "rejected", 1),
        ("stale_info", "medium", "deferred", 1),
    ):
        db.executemany("INSERT INTO reflection_auto_candidates VALUES(?,?,?,?,?,?)",
                       [(OWNER, category, risk, status, "private-sentinel", "private-sentinel")] * count)


def add_dispatch(path):
    # A projection fixture, never a writable dispatch service.
    now = datetime.now(UTC).timestamp()
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE meta(key TEXT,value TEXT);
            INSERT INTO meta VALUES ('schema_version','1');
            CREATE TABLE executors(subject_id TEXT COLLATE NOCASE,executor_id TEXT,
                authorized_projects TEXT,adapter_kind TEXT,online_state TEXT,heartbeat_at REAL,
                max_concurrency INTEGER,model TEXT);
            CREATE TABLE tasks(subject_id TEXT COLLATE NOCASE,project_id TEXT COLLATE NOCASE,
                task_id TEXT,status TEXT,updated_at REAL,attempts_count INTEGER,description TEXT);
            CREATE TABLE attempts(subject_id TEXT,project_id TEXT,task_id TEXT,attempt_no INTEGER,
                attempt_id TEXT,executor_id TEXT,status TEXT,job_id TEXT,result_json TEXT);
            CREATE TABLE result_receipts(subject_id TEXT,task_id TEXT,attempt_id TEXT,accepted INTEGER,receipt_json TEXT);
            CREATE TABLE pull_jobs(attempt_id TEXT,job_id TEXT,state TEXT,claim_digest TEXT);
        """)
        secret = "private-sentinel"
        for n, mode in enumerate(("online", "online", "offline")):
            db.execute("INSERT INTO executors VALUES (?,?,?,?,?,?,?,?)",
                       ("demo",f"exec{n}",'["sample"]',"pull",mode,now-180*n,2,secret))
        states = ("awaiting_review","running","queued","needs_user","completed","blocked","cancelled","running")
        for i,state in enumerate(states):
            task = f"task{i}"
            count = int(state not in ("queued","blocked"))
            db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?)",
                       ("demo","sample",task,state,now-120*i,count,secret))
            if not count:
                continue
            phase = "unknown" if state=="needs_user" else state
            db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?)",
                       ("demo","sample",task,1,f"a{i}",f"exec{i%3}",phase,f"j{i}",secret))
            if state in ("completed","awaiting_review"):
                db.execute("INSERT INTO result_receipts VALUES (?,?,?,?,?)",("demo",task,f"a{i}",1,secret))
            if state=="running":
                db.execute("INSERT INTO pull_jobs VALUES (?,?,?,?)",
                           (f"a{i}",f"j{i}","running" if i==1 else "queued",secret))


def build(root: Path, *, thinker=False, work=False, reflection=False, dispatch=False) -> None:
    # Refuse pre-existing directories, including symlinks. Nothing is overwritten.
    os.umask(0o077)
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    data = root / "data"
    data.mkdir(mode=0o700)
    if dispatch:
        add_dispatch(data / "agent_dispatch.db")
    (root / "demo.json").write_text(json.dumps({
        **({"matrix_dispatch_demo": True, "matrix_dispatch": {
            "owner_user_id": OWNER, "subject_id": "demo", "project_id": "sample"}} if dispatch else {}),
        "owner_user_id": OWNER,
        "subject_id": OWNER,
        "matrix_thinker_demo": thinker,
        "matrix_reflection_demo": reflection,
        **({"matrix_work_demo": True, "pilot_owner_namespace": "sample"} if work else {}),
    }), encoding="utf-8")
    start = datetime(2026, 12, 1, 9, tzinfo=UTC)
    t0 = start.timestamp()
    with sqlite3.connect(data / "cyrene_memory.db") as db:
        db.row_factory = sqlite3.Row
        db.executescript(MEM_SQL)
        # Three days, multiple sources, enough events for several pages.
        for n in range(1, 73):
            when = (start + timedelta(hours=(n-1))).timestamp()
            role = ("user", "assistant", "tool")[n % 3]
            source = ("live", "webchat", "fixture")[n % 3]
            content = f"合成记忆 {n:02d}：英语项目进度演练；今天练习阅读与语法。"
            if n == 1:
                source = "live"
                content = "合成记忆：特殊文本 <img src=x onerror=alert(1)> & 英语练习。"
            sha = hashlib.sha256(content.encode()).hexdigest()
            db.execute("INSERT INTO event_stream VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (n, "demo-session", OWNER, "chat", role, content, sha, None, source, when))
        # Foreign-subject contamination should never appear, even with common keywords.
        db.execute("INSERT INTO event_stream VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (999, "other-session", OTHER, "chat", "user",
                    "FOREIGN_SENTINEL 英语", None, None, "live", t0))
        db.execute("INSERT INTO l0_profile VALUES (?,?,?,?,?,?,?,?)",
                   (1, OWNER, "interest", "兴趣", "模拟英语学习", .8, t0, t0+3600))
        db.execute("INSERT INTO l1_working VALUES (?,?,?,?,?)",
                   (1, OWNER, "当前进度", "已完成模拟阅读练习，下一步词汇复习", t0+7200))
        db.execute("INSERT INTO l2_events VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (1, OWNER, t0, "一次合成阅读练习", "[]", "[]", "平稳", .5, t0+10800, ""))
        db.execute("INSERT INTO relationship_state VALUES (?,?,?,?)",
                   (OWNER, "初识", "平稳", t0+14400))
        db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?)",
                   (1, OWNER, "英语合成项目", "active", "本周完成模拟词汇复习", t0, t0+18000))
        db.execute("INSERT INTO auto_facts VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (1, "keyword", "英语", "英语", "demo-session", OWNER, "assistant", 1, 1, t0, t0))
        # Raw IDs and event IDs intentionally differ. The persisted bridge plus
        # canonical hashes establish provenance; matching timestamps/text do not.
        event = db.execute("SELECT * FROM event_stream WHERE id=1").fetchone()
        db.execute("INSERT INTO raw_logs VALUES (?,?,?,?,?,?,?)",
                   (101, OWNER, event["role"], event["content"], event["created_at"], None, 1))
        raw = db.execute("SELECT * FROM raw_logs WHERE id=101").fetchone()
        raw_fields = ("id", "user_id", "role", "content", "created_at", "expires_at")
        event_fields = ("id", "session", "user_id", "kind", "role", "content", "sha256", "ref", "source", "created_at")
        db.execute("INSERT INTO reflection_raw_event_links VALUES (?,?,?,?,?)",
                   (101, 1, OWNER, _source_sha256(raw, raw_fields), _source_sha256(event, event_fields)))
        reflect_sha = hashlib.sha256(json.dumps([[101, raw["role"], raw["content"]]], ensure_ascii=False,
                                                sort_keys=True).encode()).hexdigest()
        db.execute("INSERT INTO reflection_batches VALUES (?,?,?,?,?,?,?,?)",
                   ("demo-reflection", OWNER, "101", reflect_sha, "committed", None, t0+21600, t0+22000))
        db.execute("INSERT INTO reflection_control VALUES (?,?,?,?,?,?)", (OWNER, "off", 0, 0, None, 1))
        # This archive references a deliberately missing raw row. The UI may show
        # archive metadata; it must NOT open zip_path or infer the missing text.
        db.execute("INSERT INTO archive_batches VALUES (?,?,?,?,?,?,?,?,?)",
                   ("demo-archive", OWNER, "raw_logs", "909", "0"*64, "not-a-real-archive.zip",
                    "committed", t0+25200, t0+25300))
        db.execute("INSERT INTO embeddings VALUES (?,?,?)", (1, "event", t0))
    _create_empty(data / "core.db", CORE_SQL)
    _create_empty(data / "thinker.db", THINK_SQL)
    if work:
        with sqlite3.connect(data / "cyrene_memory.db") as db:
            db.executemany("INSERT INTO tasks VALUES(?,?,?,?,?,?,?)", [
                (n, OWNER, f"展览筹备 · 作品 {n}", status, "核对展签与展位", t0+n, t0+n+60)
                for n,status in enumerate(["paused","done","archived"]+["active"]*22,2)
            ])
            db.execute("INSERT INTO tasks VALUES(27,?,'hidden-other','active','other',?,?)",(OTHER,t0,t0))
        with sqlite3.connect(data / "pilot_projects_qq_canary.db") as db:
            db.executescript("""
                CREATE TABLE projects(project_key TEXT PRIMARY KEY,owner_namespace TEXT,owner_account TEXT);
                CREATE TABLE binding_events(binding_id TEXT PRIMARY KEY,namespace TEXT,account TEXT,project_key TEXT);
                CREATE TABLE state_versions(project_key TEXT,writer_binding_id TEXT);
                INSERT INTO state_versions VALUES ('one','ok'),('one','ok'),('one','other');
            """)
            db.executemany("INSERT INTO projects VALUES(?,'sample',?)",
                           [('one',OWNER),('two',OWNER),('three',OTHER)])
            db.executemany("INSERT INTO binding_events VALUES(?,'sample',?,'one')",
                           [('ok',OWNER),('other',OTHER)])
    if reflection:
        with sqlite3.connect(data / "cyrene_memory.db") as db:
            add_reflection(db, datetime.now(UTC).timestamp())
    if thinker:
        with sqlite3.connect(data / "thinker.db") as db:
            add_activity(db, datetime.now(UTC).timestamp())
    for file in (*data.glob("*.db"), root / "demo.json"):
        file.chmod(0o600)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="new directory that does not yet exist")
    parser.add_argument("--thinker", action="store_true", help="include synthetic scheduler history")
    parser.add_argument("--work",action="store_true",help="add synthetic tasks and project aggregates")
    parser.add_argument("--reflection", action="store_true", help="include synthetic review metadata")
    parser.add_argument("--dispatch", action="store_true", help="include synthetic dispatch metadata")
    args = parser.parse_args()
    build(args.root, thinker=args.thinker, work=args.work, reflection=args.reflection, dispatch=args.dispatch)
    print("Created synthetic database and demo.json; no existing data was read.")
