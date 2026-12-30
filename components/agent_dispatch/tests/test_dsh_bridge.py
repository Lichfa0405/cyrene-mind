"""Synthetic orders + a real local gateway process. No provider or container."""

import json
import os
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from agent_dispatch import dsh_bridge as b
from agent_dispatch.errors import AdapterError
from agent_dispatch.management import ProjectDesk
from agent_dispatch.pull import PullAdapter
from agent_dispatch.service import AgentDispatchService

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux gateway")

_FIXTURE = r"""
import sys, os, json, time, pathlib
base = pathlib.Path(__file__).parent
mode = (base/'mode').read_text()
req = json.load(sys.stdin)
assert not sys.argv[1:]
assert 'TEST_SECRET' not in os.environ and 'HOME' in os.environ
assert pathlib.Path.cwd() == pathlib.Path.home() and not list(pathlib.Path.cwd().iterdir())
assert req['protocol'] == 'cyrene-dsh/1'
def emit(event, **kwargs):
    print(json.dumps(dict(protocol=req['protocol'], nonce=req['nonce'], event=event, **kwargs)), flush=True)
print('private diagnostic', file=sys.stderr)
if req['op']=='probe':
    assert set(req)=={'op','protocol','nonce'}
    if mode=='slow_probe':
        (base/'probe').touch()
        time.sleep(0.4)
    if mode=='noisy':
        print('diagnostic stdout')
    if mode=='probe_timeout':
        time.sleep(8)
    emit(mode if mode in ('missing_credential','unavailable') else 'ready')
    sys.exit(0)
assert set(req)=={'op','protocol','nonce','task'}
assert req['op']=='review'
assert set(req['task'])=={'title','description','additional_requirements'}
with (base/'calls').open('a') as f:
    print(json.dumps(req['task']),file=f)
if mode=='orphan':
    import subprocess
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)'],
                             stdout=subprocess.DEVNULL)
    (base/'pid').write_text(str(child.pid))
if mode=='sleep':
    (base/'pid').write_text(str(os.getpid()))
    time.sleep(8)
if mode=='flood':
    print('a'*100000)
if mode=='wrong':
    req['nonce']='wrong'
if mode=='malformed':
    print('{')
if mode=='many':
    for _ in range(65):
        emit('progress')
emit('progress')
if mode=='partial':
    sys.exit(0)
if mode=='duplicate':
    emit('result',summary='another')
if mode=='tool':
    emit('tool_call')
if mode=='challenge':
    emit('result',summary=req['task']['description'].splitlines()[-1])
elif mode=='extra':
    emit('result',summary='ok',reasoning_content='internal')
elif mode=='empty':
    emit('result',summary=' ')
elif mode=='long':
    emit('result',summary='x'*4001)
else:
    emit('result',summary='核对完成')
sys.exit(2 if mode=='nonzero' else 0)
"""


@pytest.fixture
def order(tmp_path, monkeypatch):
    path = tmp_path / "dispatch.db"
    gateway = tmp_path / "fixture"
    gateway.write_text(f"#!{sys.executable}\n" + _FIXTURE)
    gateway.chmod(0o700)
    mode = tmp_path / "mode"
    mode.write_text("ready")
    monkeypatch.setattr(b, "_GATEWAY", gateway)
    monkeypatch.setattr(b, "_installed", lambda: True)
    monkeypatch.setenv("TEST_SECRET", "not-inherited")
    svc = AgentDispatchService(path)
    spec = dict(
        executor_id="reviewer",
        platform="dsh",
        adapter_kind="pull",
        capabilities=["text_review"],
        authorized_projects=["proj"],
        online_state="online",
        remaining_percent=99,
    )
    svc.register_executor("owner", spec)
    pull = PullAdapter(svc, "owner", "reviewer", "proj")
    svc.register_adapter("reviewer", pull)
    desk = ProjectDesk(path, "owner", "proj")
    task = desk.apply(
        "create",
        authorized=lambda: True,
        executor="reviewer",
        profile="text_review",
        title="文案",
        description="text $(not-a-command)",
        key="a" * 32,
    )["task"]

    def act(op, **kw):
        return desk.apply(
            op, authorized=lambda: True, task=task, version=desk.inspect(task)["version"], **kw
        )

    def offer():
        return svc.dispatch_once("owner")["outcomes"][0]["attempt_id"]

    def state():
        return desk.inspect(task)["state"]

    def calls():
        log = tmp_path / "calls"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def run(attempt):
        return b.run(path, "owner", "proj", "reviewer", attempt)

    return SimpleNamespace(**locals())


def test_exchange_and_rework(order):
    o = order
    o.act("pause")
    o.act("append", text="用中文")
    o.act("resume")
    first = o.offer()
    assert o.run(first) == {"state": "succeeded"}
    assert o.run(first)["state"] == "not_claimed"
    assert o.calls() == [
        dict(title="文案", description="text $(not-a-command)", additional_requirements=["用中文"])
    ]
    o.svc.poll_once("owner")
    assert o.state() == "awaiting_review"
    assert o.desk.inspect(o.task)["summary"] == "核对完成"
    o.act("rework", text="核对序号")
    second = o.offer()
    assert second != first
    assert o.run(first)["state"] == "not_claimed"
    assert o.run(second)["state"] == "succeeded"
    assert o.calls()[-1]["additional_requirements"] == ["用中文", "核对序号"]
    o.svc.poll_once("owner")
    o.act("approve")
    assert o.state() == "completed"


@pytest.mark.parametrize("mode", ["noisy", "missing_credential", "unavailable", "probe_timeout"])
def test_preflight_before_claim(order, mode, monkeypatch):
    o = order
    if mode == "probe_timeout":
        monkeypatch.setattr(b, "_PROBE_SECONDS", 0.25)
    o.mode.write_text(mode)
    attempt = o.offer()
    result = o.run(attempt)
    assert result["state"] == "not_claimed"
    if mode == "missing_credential":
        assert result["reason"] == mode
    assert not o.calls()
    with sqlite3.connect(o.path) as db:
        assert db.execute("SELECT state,claim_digest FROM pull_jobs").fetchone() == ("queued", None)
    o.mode.write_text("ready")
    assert o.run(attempt)["state"] == "succeeded"


@pytest.mark.parametrize(
    "mode",
    [
        "wrong",
        "malformed",
        "partial",
        "duplicate",
        "many",
        "tool",
        "extra",
        "empty",
        "long",
        "nonzero",
        "flood",
        "sleep",
    ],
)
def test_unknown_no_retry(order, mode, monkeypatch):
    o = order
    if mode == "sleep":
        monkeypatch.setattr(b, "_RUN_SECONDS", 0.4)
    o.mode.write_text(mode)
    attempt = o.offer()
    assert o.run(attempt) == {"state": "unconfirmed", "reason": "execution_unconfirmed"}
    assert o.run(attempt)["state"] == "not_claimed"
    assert len(o.calls()) == 1
    o.svc.poll_once("owner")
    assert o.state() == "needs_user"
    assert not o.pull.claim()["claimed"]
    assert not any(row["dispatched"] for row in o.svc.dispatch_once("owner")["outcomes"])
    if mode == "sleep":
        with pytest.raises(ProcessLookupError):
            os.kill(int((o.tmp_path / "pid").read_text()), 0)


def test_two_consumers(order):
    attempt = order.offer()
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(order.run, [attempt, attempt]))
    assert sorted(r["state"] for r in outcomes) == ["not_claimed", "succeeded"]
    assert len(order.calls()) == 1


@pytest.mark.parametrize("reason", ["cancel", "revoke"])
def test_stop_is_not_remote_confirmation(order, reason):
    o = order
    o.mode.write_text("sleep")
    attempt = o.offer()
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(o.run, attempt)
        for _ in range(100):
            if (o.tmp_path / "pid").exists():
                break
            time.sleep(0.03)
        assert (o.tmp_path / "pid").exists()
        if reason == "cancel":
            o.act("cancel")
        else:
            o.svc.register_executor("owner", dict(o.spec, authorized_projects=["other"]))
        assert future.result(timeout=3)["state"] == "unconfirmed"
    o.svc.poll_once("owner")
    assert o.state() == ("cancelling" if reason == "cancel" else "needs_user")
    assert len(o.calls()) == 1


def test_abandon_invalidates_capability(order):
    o = order
    o.offer()
    claim = o.pull.claim()
    job, token = claim["job_id"], claim["token"]
    with pytest.raises(AdapterError):
        o.pull.abandon(job, "forged")
    assert o.pull.status("reviewer", job)["state"] == "running"
    o.pull.abandon(job, token)
    assert o.pull.status("reviewer", job)["state"] == "unknown"
    with pytest.raises(AdapterError):
        o.pull.worker("finish", job, token, {"status": "succeeded", "summary": "late"})


def test_scope_and_profile(order):
    o = order
    attempt = o.offer()
    for scope in [
        ("Owner", "proj", "reviewer", attempt),
        ("owner", "Proj", "reviewer", attempt),
        ("owner", "proj", "other", attempt),
        ("owner", "proj", "reviewer", "other"),
    ]:
        assert b.run(o.path, *scope)["state"] == "not_claimed"
    o.svc.register_executor("owner", dict(o.spec, platform="other"))
    assert o.run(attempt)["state"] == "not_claimed"
    assert not o.calls()


def test_gateway_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "_GATEWAY", tmp_path / "missing")
    assert (
        b.run(tmp_path / "missing.db", "owner", "proj", "worker", "attempt")["reason"]
        == "gateway_unavailable"
    )
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "payload",
    [
        b'{"event":"ready","event":"ready","nonce":"n","protocol":"cyrene-dsh/1"}',
        b"[]",
        b"\xff",
        b"",
        b'{"event":"ready","nonce":"n","protocol":"wrong"}',
    ],
)
def test_bad_probe(payload):
    with pytest.raises((b._Abort, ValueError)):
        b._decode(payload, "n", True)


def test_group_outlives_leader(order):
    order.mode.write_text("orphan")
    assert order.run(order.offer())["state"] == "unconfirmed"
    pid = int((order.tmp_path / "pid").read_text())
    stat = Path(f"/proc/{pid}/stat")
    for _ in range(50):
        try:
            if stat.read_text().split()[2] == "Z":
                return
        except FileNotFoundError:
            return
        time.sleep(0.02)
    pytest.fail("gateway descendant still running")


def test_cancel_while_probing(order):
    order.mode.write_text("slow_probe")
    attempt = order.offer()
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(order.run, attempt)
        for _ in range(100):
            if (order.tmp_path / "probe").exists():
                break
            time.sleep(0.02)
        assert (order.tmp_path / "probe").exists()
        order.act("cancel")
        assert future.result(timeout=3)["state"] == "not_claimed"
    assert order.calls() == []


def test_giant_payload_before_claim(order, monkeypatch):
    attempt = order.offer()
    monkeypatch.setattr(b, "_LIMIT", 160)
    assert order.run(attempt)["state"] == "not_claimed"
    assert not order.calls()
    assert order.pull.claim(attempt=attempt)["claimed"]


def test_cli_failure_no_echo(order, monkeypatch, capsys):
    order.mode.write_text("missing_credential")
    args = [
        "b04",
        "--db",
        str(order.path),
        "--executor",
        "reviewer",
        "--subject",
        "owner",
        "--project",
        "proj",
        "--approve-attempt",
        order.offer(),
    ]
    monkeypatch.setattr(sys, "argv", args)
    assert b.main() == 2
    std = capsys.readouterr()
    assert not std.err
    assert json.loads(std.out) == dict(state="not_claimed", reason="missing_credential")


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("challenge", "awaiting_review"),
        ("ready", "challenge_mismatch"),
        ("missing_credential", "not_claimed"),
    ],
)
def test_isolated_acceptance(order, mode, expected):
    from agent_dispatch.dsh_acceptance import check

    order.mode.write_text(mode)
    assert check()["state"] == ("missing_credential" if mode == "missing_credential" else "ready")
    assert not order.calls()
    result = check(submit=True)
    assert result["state"] == expected
    assert len(order.calls()) == (0 if mode == "missing_credential" else 1)
    assert "B04-" not in str(result)
    assert order.state() == "queued"
