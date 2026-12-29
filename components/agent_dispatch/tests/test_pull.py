import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from agent_dispatch.errors import AdapterError, DispatchError
from agent_dispatch.pull import PullAdapter
from support import PROJECT, SUBJECT, World, report, task

GOOD = dict(report(), status="succeeded")


def setup_job(tmp_path, *, dispatch=True, manual=True):
    w = World(tmp_path, stale_after=600)
    a = PullAdapter(w.svc, SUBJECT, "worker", PROJECT)
    w.add_executor("worker", adapter=a, adapter_kind="pull")
    rules = ["summary_present", "tests_passed"]
    if manual:
        rules.append("manual_review")
    tid = w.submit([task("check", rules=rules)])["tasks"][0]["task_id"]
    if dispatch:
        assert w.svc.dispatch_once(SUBJECT)["outcomes"][0]["dispatched"]
    return w, a, tid


def credentials(claim):
    return claim["job_id"], claim["token"]


def test_restart_and_review(tmp_path):
    w, a, tid = setup_job(tmp_path)
    claim = a.claim()
    assert claim["task"]["task_id"] == tid
    assert not {"subject_id", "idempotency_key", "lease_token"} & set(claim["task"])
    svc = w.new_service()
    b = PullAdapter(svc, SUBJECT, "worker", PROJECT)
    svc.register_adapter("worker", b)
    assert not b.claim()["claimed"]
    assert not b.worker("check", *credentials(claim))["stop"]
    b.worker("finish", *credentials(claim), GOOD)
    assert b.worker("finish", *credentials(claim), GOOD)["duplicate"]
    with pytest.raises(AdapterError):
        b.worker("finish", *credentials(claim), dict(GOOD, summary="different"))
    assert svc.poll_once(SUBJECT)["polled"] == 1
    assert svc.get_task(SUBJECT, tid)["status"] == "awaiting_review"
    svc.review_result(SUBJECT, tid, decision="pass", reviewer="human")
    assert svc.get_task(SUBJECT, tid)["status"] == "completed"
    assert claim["token"] not in json.dumps(svc.summary(SUBJECT))


def test_atomic_claim(tmp_path):
    w, a, _ = setup_job(tmp_path)
    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda _: a.claim(), range(16)))
    assert sum(x["claimed"] for x in replies) == 1


@pytest.mark.parametrize(
    "scope",
    [("other", "worker", PROJECT), (SUBJECT, "other", PROJECT), (SUBJECT, "worker", "other")],
)
def test_scope(tmp_path, scope):
    w, a, _ = setup_job(tmp_path)
    other = PullAdapter(w.svc, *scope)
    assert not other.claim()["claimed"]
    claim = a.claim()
    with pytest.raises(AdapterError):
        other.worker("finish", *credentials(claim), GOOD)
    with pytest.raises(AdapterError):
        a.worker("finish", claim["job_id"], "bad", GOOD)


@pytest.mark.parametrize(
    "bad",
    [
        {"job_id": "bad"},
        {"status": "done"},
        {"files": ["../escape"]},
        {"tests": [{"name": "x", "exit_code": True}]},
        {"summary": 1},
    ],
)
def test_report_validation(tmp_path, bad):
    w, a, _ = setup_job(tmp_path)
    claim = a.claim()
    with pytest.raises(DispatchError):
        a.worker("finish", *credentials(claim), {**GOOD, **bad})
    assert a.status("worker", claim["job_id"])["state"] == "running"


@pytest.mark.parametrize("claimed", [False, True])
def test_cancel(tmp_path, claimed):
    w, a, tid = setup_job(tmp_path)
    if claimed:
        claim = a.claim()
    w.svc.cancel_task(SUBJECT, tid)
    if claimed:
        assert w.svc.get_task(SUBJECT, tid)["status"] == "cancelling"
        assert a.worker("check", *credentials(claim))["stop"]
        with pytest.raises(AdapterError):
            a.worker("finish", *credentials(claim), GOOD)
        a.worker("stopped", *credentials(claim))
        w.svc.poll_once(SUBJECT)
    assert not a.claim()["claimed"]
    assert w.svc.get_task(SUBJECT, tid)["status"] == "cancelled"


@pytest.mark.parametrize("claimed", [False, True])
@pytest.mark.parametrize("cause", ["timeout", "revoked", "offline", "change"])
def test_no_expansion(tmp_path, claimed, cause):
    w, a, tid = setup_job(tmp_path)
    if claimed:
        claim = a.claim()
    if cause == "timeout":
        w.clock.advance(300)
    elif cause == "change":
        with w.svc._connect() as db:
            db.execute("UPDATE tasks SET title='changed'")
    else:
        w.add_executor(
            "worker",
            adapter=a,
            adapter_kind="pull",
            projects=() if cause == "revoked" else (PROJECT,),
            online="offline" if cause == "offline" else "online",
        )
    if claimed:
        assert a.worker("check", *credentials(claim))["stop"]
        with pytest.raises(AdapterError):
            a.worker("finish", *credentials(claim), GOOD)
    assert not a.claim()["claimed"]
    w.svc.poll_once(SUBJECT)
    assert w.svc.get_task(SUBJECT, tid)["attempts"][0]["status"] == "unknown"
    assert not w.svc.dispatch_once(SUBJECT)["outcomes"][0]["dispatched"]


def test_ack_loss(tmp_path, monkeypatch):
    w, a, tid = setup_job(tmp_path, dispatch=False)
    submit = a.submit

    def lose(request):
        assert submit(request) == submit(request)
        raise AdapterError("lost ack")

    monkeypatch.setattr(a, "submit", lose)
    w.svc.dispatch_once(SUBJECT)
    assert not a.claim()["claimed"]
    assert w.svc.verify_unknown(SUBJECT, tid)["verified"]
    assert a.claim()["claimed"]
    assert not a.claim()["claimed"]


def test_manual_gate(tmp_path):
    w, a, tid = setup_job(tmp_path, dispatch=False, manual=False)
    assert not w.svc.dispatch_once(SUBJECT)["outcomes"][0]["dispatched"]
    assert not a.claim()["claimed"]


def test_no_synthetic_fallback(tmp_path):
    from agent_dispatch.adapters import SyntheticAdapter

    w, a, tid = setup_job(tmp_path, dispatch=False)
    w.svc.register_adapter("worker", SyntheticAdapter("worker"))
    assert w.svc.selection_preview(SUBJECT, tid)["selected"] is None
    assert not w.svc.dispatch_once(SUBJECT)["outcomes"][0]["dispatched"]
    assert not a.claim()["claimed"]


def test_stale_before_claim(tmp_path):
    w, a, tid = setup_job(tmp_path)
    w.svc.stale_after = 1
    w.clock.advance(2)
    assert not a.claim()["claimed"]
    w.svc.poll_once(SUBJECT)
    assert w.svc.get_task(SUBJECT, tid)["attempts"][0]["status"] == "unknown"


def test_stopped_is_not_voluntary_cancel(tmp_path):
    w, a, tid = setup_job(tmp_path)
    job = a.claim()
    w.clock.advance(310)
    with pytest.raises(AdapterError):
        a.worker("stopped", *credentials(job))
    w.svc.poll_once(SUBJECT)
    assert w.svc.get_task(SUBJECT, tid)["attempts"][0]["status"] == "unknown"
