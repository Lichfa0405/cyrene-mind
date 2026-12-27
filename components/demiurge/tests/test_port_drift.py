"""R2.4-04 incremental checks. Temporary synthetic databases, no real transport."""

import asyncio
import json
import sqlite3
from contextlib import closing

import pytest
from test_port_host import Model, populate, prepare
from test_port_host import case as case

from components.demiurge.thinker import wake_evidence


async def run(app):
    app.start()
    try:
        async with asyncio.timeout(6):
            while (job := app.scheduler.store.list()[0])["status"] in ("queued", "running"):
                await asyncio.sleep(0.04)
            return job, app.archive.read(job["run_id"])
    finally:
        await app.close()


@pytest.mark.parametrize(
    "change", ["project", "time", "link", "legacy", "replace", "midread", "invalid_ref", "positive"]
)
def test_drift(case, change, monkeypatch):
    make, db, model, cfg = case
    app = make()
    payload = prepare(app, "old" if change == "legacy" else "new")
    digest = wake_evidence.fingerprint(app, payload)
    store = app.scheduler.store
    job = store.submit("trial", payload, payload["fingerprint"], payload["timeout"])
    scope = cfg["scopes"]["new"]
    if change == "project":
        scope["projects"]["one"].remove("event:2")
    if change == "link":
        scope["links"]["l2:1"] = ["event:7"]
    if change == "time":
        scope["since"] = 2
    if change == "legacy":
        cfg["scopes"]["old"]["until"] = 60

    def replace():
        db.rename(db.with_suffix(".saved"))
        populate(db, "unexpected-canary")

    if change == "replace":
        replace()
    current = make()

    async def complete(self, messages, **kwargs):
        self.seen.append(json.loads(messages[-1]["content"])["evidence"])
        if len(self.seen) == 1:
            if change == "midread":
                replace()
            return {"content": json.dumps({"action": "query", "query": {"from_ref": "l2:1"}})}
        return {
            "content": json.dumps(
                {
                    "action": "final",
                    "conclusion": "selected",
                    "reason": "source",
                    "unknown": "time",
                    "refs": ["event:7" if change == "invalid_ref" else "event:1"],
                }
            )
        }

    monkeypatch.setattr(Model, "complete", complete)
    if change not in ("positive", "invalid_ref", "midread"):
        with pytest.raises(ValueError):
            wake_evidence.fingerprint(current, payload)
    j, r = asyncio.run(run(current))
    assert j["job_id"] == job["job_id"] and j["attempt_no"] == 1
    assert "canary" not in str(model.seen) + str(r)
    if change == "positive":
        assert r["status"] == "completed" and current._digest(model.seen[0]) == digest
        assert r["final_refs"] == [s["ref"] for s in r["sources"]] == ["event:1"]
        assert all(s["ref"] != "event:1" for s in model.seen[0])
        assert "selected" in str(model.seen[1])
        return
    assert j["status"] == r["status"] == "failed" and not r["final_refs"] and not r["sources"]
    assert len(model.seen) == {"invalid_ref": 2, "midread": 1}.get(change, 0)


@pytest.mark.parametrize("sent", [True, False])
def test_recovery(case, sent):
    make, db, model, cfg = case
    app = make()
    p = prepare(app)
    s = app.scheduler.store
    s.submit("trial", p, p["fingerprint"], p["timeout"])
    c = s.claim("first")
    if sent:
        assert s.may_dispatch(c["job_id"], c["token"])
    recovered = make().scheduler.store
    recovered.clock = lambda: c["attempts"][0]["lease_until"] + 10
    assert recovered.reconcile() == 1
    assert recovered.claim("second") is None and not model.seen
    assert recovered.list()[0]["status"] == ("review" if sent else "interrupted")


@pytest.mark.parametrize("legacy", [True, False])
def test_nightly_wire_receipt_and_replaced_source(case, monkeypatch, legacy):
    make, db, model, cfg = case
    cfg["scheduler"]["plans"] = {"enabled": True}
    app = make()
    scheduler = app.scheduler
    now = 1800000000
    scheduler.store.clock = lambda: now
    body = {"request_id": "night", "question": "choice?", "scope_id": "old" if legacy else "new"}
    if not legacy:
        body["filters"] = {"project": "one"}
    scheduler.planner.create(
        dict(
            body,
            kind="nightly",
            reason="synthetic",
            due_at=now + 60,
            max_runs=4,
            interval_seconds=86400,
        )
    )

    async def complete(self, messages, **kwargs):
        self.seen.append(json.loads(messages[-1]["content"])["evidence"])
        answer = {
            "conclusion": "selected",
            "reason": "event",
            "unknown": "time",
            "refs": ["event:1" if legacy else "event:5"],
        }
        if not legacy:
            answer["action"] = "final"
        return {"content": json.dumps(answer)}

    monkeypatch.setattr(Model, "complete", complete)

    def tick(day):
        scheduler.store.clock = lambda: now + 60 + 86400 * day
        scheduler.planner.tick()
        return scheduler.planner.listing()["history"][0]["action"]

    async def execute():
        claim = scheduler.store.claim("offline")
        assert claim["source"] == "schedule"
        await app.execute_job(claim, scheduler.store, asyncio.Event())
        scheduler.store.reconcile()
        record = app.archive.read(claim["run_id"])
        assert record["status"] == "completed"
        assert record["initial_evidence_digest"] == app._digest(model.seen[-1])
        assert record["initial_evidence_digest"] == wake_evidence.fingerprint(
            app, app.prepare_job(body)
        )
        return record["initial_evidence_digest"]

    tick(0)
    first = asyncio.run(execute())
    assert tick(1) == "unchanged"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("UPDATE event_stream SET content='revised' WHERE id=?", (1 if legacy else 5,))
        conn.commit()
    tick(2)
    assert asyncio.run(execute()) != first
    db.rename(db.with_suffix(".saved"))
    populate(db, "replacement-canary")
    assert tick(3) == "evidence_error"
    assert len(model.seen) == len(scheduler.store.list()) == 2
    assert "canary" not in str(model.seen)
