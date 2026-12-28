"""Local HTTP response parsing and real Thinker integration. No actual sockets."""
import asyncio
import io
import json
import sqlite3
import sys
import threading
from contextlib import closing
from dataclasses import replace
from http.client import HTTPResponse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from components.demiurge import thinker
from components.demiurge.model_port import ConfigError, ModelFailure, bind, client, load

EXAMPLE = Path(__file__).resolve().parents[1] / "model_port" / "example.json"
TOKEN = "FAKE-ONLY-DO-NOT-STORE"
PROMPT = [{"role": "user", "content": "synthetic"}]
USAGE = {"prompt_tokens": 30, "completion_tokens": 5, "total_tokens": 35,
         "prompt_cache_hit_tokens": 10, "prompt_cache_miss_tokens": 20}


def envelope(content="OK", finish="stop", usage=USAGE):
    return {"choices": [{"message": {"role": "assistant", "content": content,
                                     "reasoning_content": "PRIVATE-TRACE"},
                         "finish_reason": finish}], "usage": usage}


class Wire:
    """Capture only call counts, parse fixture bytes with stdlib HTTPResponse."""

    def __init__(self):
        self.body = None
        self.status = 200
        self.calls = self.connections = self.closed = 0
        self.connect_hook = self.reply_hook = None
        self.sock = self

    def __call__(self, host, timeout):
        assert host == "api.deepseek.com" and timeout > 0
        self.connections += 1
        return self

    def connect(self):
        if self.connect_hook:
            self.connect_hook()

    def settimeout(self, seconds):
        assert 0 < seconds <= 120

    def request(self, method, path, body, headers):
        self.calls += 1
        assert (method, path) == ("POST", "/v1/chat/completions")
        assert headers["Authorization"] == "Bearer " + TOKEN
        payload = json.loads(body)
        assert set(payload) == {"messages", "stream", "model"}
        assert payload["model"] == "deepseek-flash" and payload["stream"] is False

    def makefile(self, mode):
        body = self.body if self.body is not None else json.dumps(envelope()).encode()
        return io.BytesIO((f"HTTP/1.1 {self.status} synthetic\r\nContent-Length: {len(body)}"
                           "\r\nLocation: https://invalid.example\r\n\r\n").encode() + body)

    def getresponse(self):
        if self.reply_hook:
            self.reply_hook()
        response = HTTPResponse(self)
        response.begin()
        return response

    def close(self):
        self.closed += 1


@pytest.fixture(autouse=True)
def wire(monkeypatch):
    stub = Wire()
    monkeypatch.setattr(client, "HTTPSConnection", stub)
    return stub


def bound():
    profile = replace(load(EXAMPLE), enabled=True)
    return bind(profile, {profile.key_env: TOKEN}, allow_network=True)


def model():
    return bound()[1]["review"]


def test_double_opt_in(wire):
    profile = load(EXAMPLE)
    assert profile.enabled is False

    class Forbidden:
        def get(self, key):
            pytest.fail("unexpected credential read")

    with pytest.raises(ConfigError):
        bind(profile, Forbidden(), allow_network=True)
    for grant in (1, "true", None, False):
        with pytest.raises(ConfigError):
            bind(replace(profile, enabled=True), Forbidden(), allow_network=grant)
    assert not wire.connections


@pytest.mark.parametrize("change", [{"enabled": 1}, {"model": "other"}, {"alias": "x/2"},
                                    {"provider": "other"}, {"request_timeout_seconds": True},
                                    {"request_timeout_seconds": 0}, {"request_timeout_seconds": 121},
                                    {"key_env": "UNRELATED"}, {"token": TOKEN},
                                    {"endpoint": "http://elsewhere"}, {"fallback_model": "other"}])
def test_reject_profile(change, tmp_path):
    path = tmp_path / "profile"
    path.write_text(json.dumps({**json.loads(EXAMPLE.read_text()), **change}))
    with pytest.raises(ConfigError) as caught:
        load(path)
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize("bad", [b"{", b"{}", b"\xff", b" "*8193, b'{"enabled":true,"enabled":false}'])
def test_bad_files(bad, tmp_path):
    path = tmp_path / "bad"
    path.write_bytes(bad)
    with pytest.raises(ConfigError):
        load(path)


@pytest.mark.parametrize("key", ["", None, 1, "bad key", "a\r\n", "x"*513])
def test_bad_key(key, wire):
    profile = replace(load(EXAMPLE), enabled=True)
    with pytest.raises(ConfigError):
        bind(profile, {profile.key_env: key}, allow_network=True)
    assert not wire.connections


@pytest.mark.parametrize("status", [301, 307, 400, 401, 403, 429, 500, 502, 503, 504])
def test_http_failure_no_retry_or_redirect(status, wire):
    wire.status = status
    wire.body = TOKEN.encode()
    settings, models = bound()
    clients, rates = thinker.inference.clients(settings, models, None)
    attempts = []
    with pytest.raises(ModelFailure):
        asyncio.run(thinker.inference.invoke(clients, rates, PROMPT, attempts, False, float("inf")))
    assert len(attempts) == wire.calls == wire.closed == 1
    assert attempts[0]["http_status"] == status
    assert attempts[0]["outcome_unknown"] == (status >= 500 or status < 400)
    assert TOKEN not in str(attempts)


@pytest.mark.parametrize("body", [b"", b"bad", b'{"choices":[]}', b"x"*1048577,
                                  b'{"choices":[],"choices":[]}', b"null",
                                  json.dumps(envelope(finish=None)).encode(),
                                  json.dumps(envelope("")).encode()])
def test_bad_response(body, wire):
    wire.body = body
    with pytest.raises(ModelFailure) as caught:
        asyncio.run(model().complete(PROMPT))
    assert caught.value.info["outcome_unknown"] and wire.calls == 1


@pytest.mark.parametrize("usage", [None, {}, {"prompt_tokens": True},
                                   dict(USAGE, total_tokens=7), dict(USAGE, prompt_cache_hit_tokens=40)])
def test_missing_or_invalid_usage(usage, wire):
    wire.body = json.dumps(envelope(usage=usage)).encode()
    message = asyncio.run(model().complete(PROMPT))
    assert message.info["usage"] is None


def test_reject_tool_input_and_output(wire):
    with pytest.raises(ValueError):
        asyncio.run(model().complete(PROMPT, tools=[{}]))
    with pytest.raises(ValueError):
        asyncio.run(model().complete([{"role": "tool", "content": "x"}]))
    assert wire.calls == 0
    obj = envelope()
    obj["choices"][0]["message"]["tool_calls"] = [{}]
    wire.body = json.dumps(obj).encode()
    with pytest.raises(ModelFailure):
        asyncio.run(model().complete(PROMPT))


@pytest.mark.parametrize("phase", ["connect_hook", "reply_hook"])
def test_transport_failure(phase, wire):
    def fail():
        raise OSError(TOKEN)

    setattr(wire, phase, fail)
    with pytest.raises(ModelFailure) as caught:
        asyncio.run(model().complete(PROMPT))
    assert caught.value.info["outcome_unknown"] == (phase == "reply_hook")
    assert TOKEN not in str(caught.value) and TOKEN not in str(caught.value.info)
    assert wire.closed == 1


@pytest.mark.parametrize("phase", ["connect_hook", "reply_hook"])
def test_cancellation_fence(phase, wire):
    async def exercise():
        entered = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()

        def wait():
            loop.call_soon_threadsafe(entered.set)
            release.wait(4)

        setattr(wire, phase, wait)
        task = asyncio.create_task(model().complete(PROMPT))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()

    asyncio.run(exercise())
    assert wire.calls == int(phase == "reply_hook")
    assert wire.closed == 1


def test_late_response(wire):
    instance = model()
    instance.request_timeout = .05
    wire.reply_hook = lambda: threading.Event().wait(.15)
    with pytest.raises(ModelFailure) as caught:
        asyncio.run(instance.complete(PROMPT))
    assert caught.value.info["error_code"] == "deadline_exceeded"
    assert caught.value.info["outcome_unknown"] and wire.calls == 1


@pytest.mark.parametrize("finish", ["stop", "length", "content_filter"])
def test_real_thinker_archive(tmp_path, wire, finish):
    db = tmp_path / "cyrene_memory.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript("CREATE TABLE event_stream(id INTEGER PRIMARY KEY, user_id TEXT, "
                           "created_at REAL, role TEXT, content TEXT);"
                           "INSERT INTO event_stream VALUES(1,'owner',10,'user','blue');")
    before = db.read_bytes()
    final = {"action": "final", "reason": "selected", "conclusion": "blue",
             "unknown": "not deployed", "refs": ["event:1"]}
    wire.body = json.dumps(envelope(json.dumps(final), finish)).encode()

    async def exercise():
        settings, models = bound()
        app = thinker.build(tmp_path, "owner", {
            **settings, "enabled": True, "retrieval": {"max_rounds": 0},
            "rates_per_million": {"review": {"currency": "CNY", "hit": 1, "miss": 2, "output": 3}},
            "scopes": {"demo": {"projects": {"p": ["event:1"]}, "sources": ["event"],
                                "since": 1, "until": 100, "links": {}}},
        }, models)
        try:
            submitted = await app.request("POST", "submit", {}, {
                "request_id": "demo1", "question": "decision?", "scope_id": "demo",
            })
            await app.active
            return app.archive.read(submitted["run_id"])
        finally:
            await app.close()

    result = asyncio.run(exercise())
    assert result["status"] == ("completed" if finish == "stop" else "failed")
    assert result["attempts"][0]["estimated_cost"]["amount"] == "0.000065"
    assert wire.calls == 1 and db.read_bytes() == before
    raw = (tmp_path / "thinker.db").read_bytes()
    assert TOKEN.encode() not in raw and b"PRIVATE-TRACE" not in raw


def test_credential_echo_rejected(wire):
    wire.body = json.dumps(envelope("unexpected " + TOKEN)).encode()
    with pytest.raises(ModelFailure) as caught:
        asyncio.run(model().complete(PROMPT))
    assert TOKEN not in str(caught.value)


def test_cross_request_isolation(wire):
    async def exercise():
        result = await asyncio.gather(*(model().complete(PROMPT) for _ in range(8)))
        result[0].info["usage"]["total_tokens"] = 0
        assert all(item.info["usage"]["total_tokens"] == 35 for item in result[1:])

    asyncio.run(exercise())
    assert wire.calls == 8


def test_dispatch_denied_by_host(wire):
    settings, models = bound()
    clients, rates = thinker.inference.clients(settings, models, None)
    with pytest.raises(RuntimeError, match="dispatch denied"):
        asyncio.run(thinker.inference.invoke(clients, rates, PROMPT, [], False, float("inf"),
                                            before_dispatch=lambda alias: False))
    assert wire.connections == 0


@pytest.mark.parametrize(("hit", "miss", "output", "total", "valid", "cost"), [
    (10, 20, 5, 34, False, None),
    (10, 20, 5, 36, False, None),
    (10, 20, 5, 35, True, "0.000065"),
    (10, 20, None, 29, False, None),
    (10, 20, None, 31, True, None),
    (10, None, 5, 14, False, None),
    (None, 20, 5, 24, False, None),
    (None, 20, 5, 25, True, None),
    (0, 0, 0, 0, True, "0"),
    (10, 20, 5, None, True, "0.000065"),
])
def test_partial_usage_through_thinker(wire, hit, miss, output, total, valid, cost):
    parts = {"prompt_cache_hit_tokens": hit, "prompt_cache_miss_tokens": miss,
             "completion_tokens": output, "total_tokens": total}
    usage = {k: v for k, v in parts.items() if v is not None}
    wire.body = json.dumps(envelope(usage=usage)).encode()
    settings, models = bound()
    settings["rates_per_million"] = {"review": {"currency": "CNY", "hit": 1, "miss": 2, "output": 3}}
    clients, rates = thinker.inference.clients(settings, models, None)
    attempts = []
    response = asyncio.run(thinker.inference.invoke(
        clients, rates, PROMPT, attempts, False, float("inf")))
    assert wire.calls == 1 and response["content"] == "OK"
    assert attempts[0]["usage"] == (usage if valid else None)
    expected = {"currency": "CNY", "amount": cost} if cost is not None else None
    assert attempts[0]["estimated_cost"] == expected


@pytest.mark.parametrize("stop", ["cancel", "timeout"])
def test_stop_during_socket_setup(wire, stop):
    async def exercise():
        entered = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()

        def pause(seconds):
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(4)

        wire.settimeout = pause
        instance = model()
        if stop == "timeout":
            instance.request_timeout = .25
        task = asyncio.create_task(instance.complete(PROMPT))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            if stop == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(ModelFailure) as caught:
                    await task
                assert caught.value.info["error_code"] == "deadline_exceeded"
        finally:
            release.set()

    asyncio.run(exercise())
    assert wire.calls == 0 and wire.closed == 1


@pytest.mark.parametrize("mode", [
    "peer_cancel", "signal", "expired", "store_error", "unhealthy", "in_flight", "normal",
])
def test_queued_send_guard(tmp_path, wire, mode, monkeypatch):
    """Control the instant between HTTPS setup and POST, without a scheduler poll."""
    settings, models = bound()
    settings.update(enabled=True, scheduler={"enabled": True},
                    scopes={"demo": {"event_ids": [1], "task_ids": [], "since": 0, "until": 100}})
    app = thinker.build(tmp_path, "owner", settings, models)
    store = app.scheduler.store
    p = app.prepare_job({"request_id": "probe"}, probe=True)
    key = store.submit("probe", p, p["fingerprint"], p["timeout"], job_type="probe")["job_id"]
    claim = store.claim("worker")
    entered, release = threading.Event(), threading.Event()

    def pause(*args):
        entered.set()
        assert release.wait(5)

    if mode == "in_flight":
        wire.reply_hook = pause
    else:
        wire.settimeout = pause

    def unavailable(*args):
        raise sqlite3.OperationalError("synthetic store unavailable")

    async def exercise():
        signal = asyncio.Event()
        task = asyncio.create_task(app.execute_job(claim, store, signal))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            if mode in ("peer_cancel", "in_flight"):
                assert store.cancel(key)["status"] == "cancelling"
                assert not signal.is_set()
            elif mode == "expired":
                store.clock = lambda: claim["attempts"][0]["lease_until"] + 1
            elif mode == "store_error":
                monkeypatch.setattr(store, "dispatch_deadline", unavailable)
            elif mode == "signal":
                signal.set()
            elif mode == "unhealthy":
                app.scheduler.healthy = False
            release.set()
            if mode == "store_error":
                with pytest.raises(thinker.JobStoreUnavailable):
                    await task
            else:
                await task
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
            await app.close()

    asyncio.run(exercise())
    assert wire.calls == int(mode in ("normal", "in_flight"))
    assert wire.closed == 1
    assert store.get(key)["attempts"][0]["may_dispatch"] == 1
    assert app.archive.read(claim["run_id"])["status"] == {
        "normal": "completed", "peer_cancel": "cancelled", "in_flight": "cancelled",
        "expired": "running", "signal": "running", "store_error": "running", "unhealthy": "failed",
    }[mode]
    assert getattr(app.model, "_job_send_guard", None) is None
