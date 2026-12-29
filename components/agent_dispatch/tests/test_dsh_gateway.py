"""No host samples, live account, Docker socket or model is needed."""

import json
import sys
from pathlib import Path

import pytest
from agent_dispatch import dsh_acceptance, dsh_bridge
from agent_dispatch import dsh_gateway as gw

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux gateway")
KEY = "synthetic-credential-not-exportable"
NONCE = "b" * 32
PROBE = dict(protocol="cyrene-dsh/1", nonce=NONCE, op="probe")
TASK = dict(title="合成", description="--help $(false)", additional_requirements=["补充测试"])
REQUEST = dict(PROBE, op="review", task=TASK)


def transcript():
    return [
        dict(type="session", sessionId="s1", cwd="/example"),
        dict(type="status", phase="turn_start", turn=1),
        dict(type="status", phase="step_start", turn=1, step=1),
        dict(type="thinking", text="hidden"),
        dict(type="text", text="partial"),
        dict(type="status", phase="step_end", turn=1, step=1),
        dict(type="status", phase="turn_end", turn=1, reason=dict(kind="completed")),
        dict(type="final", sessionId="s1", text="最终答案", reason=dict(kind="completed")),
    ]


def encode(events):
    return ("\n".join(json.dumps(item, ensure_ascii=False) for item in events) + "\n").encode()


def test_answer_only():
    assert gw._answer(encode(transcript()), 0) == "最终答案"
    assert gw._answer(encode(transcript()).replace(b"\n", b"\r\n"), 0) == "最终答案"


@pytest.mark.parametrize(
    "variant",
    [
        "exit",
        "truncated",
        "turn_error",
        "final_error",
        "tool",
        "other_session",
        "extra",
        "duplicate",
        "empty",
        "oversize",
        "huge",
        "bad_utf",
        "nested",
        "bad_turn",
        "bad_step",
        "wrong_session",
        "duplicate_key",
        "control",
        "wrong_phase",
        "trailing",
        "stream_only",
        "bad_role",
    ],
)
def test_invalid(variant):
    items = transcript()
    match variant:
        case "truncated":
            items.pop()
        case "turn_error":
            items[-2]["reason"] = {"kind": "error"}
        case "final_error":
            items[-1]["reason"] = {"kind": "error", "error": {"code": "MISSING_CREDENTIAL"}}
        case "tool":
            items.insert(3, {"type": "tool_call"})
        case "other_session":
            items[3]["sessionId"] = "s2"
        case "extra":
            items[-1]["tool_calls"] = [{}]
        case "duplicate":
            items.append(items[-1])
        case "empty":
            items[-1]["text"] = " "
        case "oversize":
            items[-1]["text"] = "长" * 4001
        case "huge":
            items[3]["text"] = "x" * gw._OUTPUT_LIMIT
        case "nested":
            items[-1]["text"] = {"text": "no"}
        case "bad_turn":
            items[1]["turn"] = True
        case "bad_step":
            items[2]["step"] = 2
        case "wrong_session":
            items[-1]["sessionId"] = "other"
        case "control":
            items[-1]["text"] = "answer\x00"
        case "wrong_phase":
            items[5]["phase"] = "turn_end"
        case "stream_only":
            del items[-1]["text"]
        case "bad_role":
            items[0]["type"] = "final"
    data = encode(items)
    if variant == "bad_utf":
        data += b"\xff"
    if variant == "duplicate_key":
        data = data.replace(b'"type": "final"', b'"type":"status","type":"final"')
    if variant == "trailing":
        data += b"noise"
    with pytest.raises(ValueError):
        gw._answer(data, int(variant == "exit"))


@pytest.mark.parametrize(
    "bad",
    [
        dict(PROBE, nonce="invalid"),
        dict(PROBE, profile="web"),
        dict(PROBE, op="exec"),
        dict(PROBE, protocol="dsh"),
        dict(REQUEST, task=dict(TASK, argv=["--help"])),
        dict(REQUEST, task=dict(TASK, title=None)),
        dict(REQUEST, task=dict(TASK, additional_requirements="x")),
        dict(REQUEST, task=dict(TASK, description="a\x00")),
        dict(REQUEST, token="forbidden"),
    ],
)
def test_request_schema(bad):
    with pytest.raises(ValueError):
        gw.handle(json.dumps(bad).encode())


@pytest.mark.parametrize(
    "bad", [b"[]", b"{}\n{}\n", b'{"x": NaN}', b'{"op":"probe","op":"probe"}', b"x" * 65537]
)
def test_bad_json(bad):
    with pytest.raises(ValueError):
        gw.handle(bad)


@pytest.fixture
def cli(tmp_path, monkeypatch):
    # The fixture is only a CLI, not a stub of either bridge or gateway.
    executable = tmp_path / "fixture"
    executable.write_text(
        f"#!{sys.executable}\n"
        + r"""
import sys, json, os, pathlib, time
root=pathlib.Path(__file__).parent
assert set(sys.argv[1:4])=={'--profile','headless','--patch'}
assert sys.argv[5:]==['--permission-mode','read-only','--approval-policy','never','--json','-']
patch=pathlib.Path(sys.argv[4])
assert patch.read_text()==(root/'expected').read_text()
assert os.environ.get('DEEPSEEK_API_KEY')=='synthetic-credential-not-exportable'
assert os.environ.get('DSH_HOME')==str(root)
assert pathlib.Path.home()==pathlib.Path.cwd()==patch.parent
assert 'CYRENE_MODEL_DEEPSEEK_KEY' not in os.environ
assert 'OTHER_SECRET' not in os.environ
prompt=sys.stdin.read()
task=json.loads(prompt.splitlines()[-1])
assert set(task)=={'title','description','additional_requirements'}
assert 'synthetic-credential' not in prompt
assert 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb' not in prompt
(root/'called').write_text(str(patch))
print('private-stderr',file=sys.stderr)
mode=(root/'mode').read_text()
if mode=='timeout': time.sleep(10)
if mode=='flood': print('a'*600000)
rows=json.loads((root/'events').read_text())
if mode=='challenge':rows[-1]['text']=task['description'].splitlines()[-1]
if mode=='key':rows[-1]['text']=os.environ['DEEPSEEK_API_KEY']
for row in rows: print(json.dumps(row))
sys.exit(1 if mode=='error' else 0)
"""
    )
    executable.chmod(0o700)
    (tmp_path / "mode").write_text("ok")
    (tmp_path / "events").write_text(json.dumps(transcript()))
    (tmp_path / "expected").write_text(gw._PATCH)
    monkeypatch.setattr(gw, "_DSH", executable)
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    monkeypatch.setenv("OTHER_SECRET", "synthetic")
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    return executable


def test_native_command(cli, tmp_path):
    assert gw.handle(encode([PROBE]))["event"] == "ready"
    assert not (tmp_path / "called").exists()
    assert gw.handle(encode([REQUEST])) == dict(
        protocol=PROBE["protocol"], nonce=NONCE, event="result", summary="最终答案"
    )
    assert not Path((tmp_path / "called").read_text()).exists()


@pytest.mark.parametrize("key", ["", " ", "abc\ndef", None])
def test_no_fallback(cli, tmp_path, monkeypatch, key):
    monkeypatch.setenv("CYRENE_MODEL_DEEPSEEK_KEY", "not-a-dsh-key")
    if key is None:
        monkeypatch.delenv("DEEPSEEK_API_KEY")
    else:
        monkeypatch.setenv("DEEPSEEK_API_KEY", key)
    assert gw.handle(encode([PROBE]))["event"] == "missing_credential"
    with pytest.raises(gw.Rejected):
        gw.handle(encode([REQUEST]))
    assert not (tmp_path / "called").exists()


@pytest.mark.parametrize("mode", ["error", "flood", "key", "timeout"])
def test_native_failure(cli, tmp_path, monkeypatch, mode):
    (tmp_path / "mode").write_text(mode)
    if mode == "timeout":
        monkeypatch.setattr(gw, "_TIMEOUT", 0.4)
    with pytest.raises(gw.Rejected):
        gw.handle(encode([REQUEST]))
    assert not Path((tmp_path / "called").read_text()).exists()


@pytest.mark.parametrize("mode", ["challenge", "error", "missing"])
def test_full_stack(cli, tmp_path, monkeypatch, mode):
    (tmp_path / "mode").write_text(mode)
    launcher = tmp_path / "launcher"
    launcher.write_text(f"""#!{sys.executable} -I
import os, sys
sys.path.insert(0,{str(Path(gw.__file__).parent)!r})
import dsh_gateway as g
from pathlib import Path
g._DSH=Path({str(cli)!r})
os.environ['DSH_HOME']={str(tmp_path)!r}
os.environ['DEEPSEEK_API_KEY']={("" if mode == "missing" else KEY)!r}
raise SystemExit(g.main())
""")
    launcher.chmod(0o700)
    monkeypatch.setattr(dsh_bridge, "_GATEWAY", launcher)
    monkeypatch.setattr(dsh_bridge, "_installed", lambda: True)
    result = dsh_acceptance.check(submit=True)
    if mode == "challenge":
        assert result == {"state": "awaiting_review", "challenge_matched": True}
    elif mode == "missing":
        assert result == {"state": "not_claimed", "reason": "missing_credential"}
        assert not (tmp_path / "called").exists()
    else:
        assert result == {"state": "unconfirmed", "reason": "execution_unconfirmed"}


@pytest.mark.parametrize("fault", ["none", "command", "patch", "error", "success", "exit"])
def test_offline_replay(tmp_path, monkeypatch, capsys, fault):
    import zipfile

    from agent_dispatch import dsh_replay

    path = tmp_path / "fixture.zip"
    bad = transcript()
    bad[-1]["reason"] = {"kind": "error", "error": {"code": "MISSING_CREDENTIAL"}}
    bad[-1]["text"] = ""
    template = {"command": ["dsh", *gw._ARGS], "patch_template": gw._PATCH}
    if fault == "command":
        template["command"][-1] = "unsafe"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("dsh/success_raw.jsonl", encode(transcript() if fault != "success" else bad))
        z.writestr("dsh/failure_raw.ndjson", encode(bad if fault != "error" else transcript()))
        z.writestr("dsh/model_patch_template.yml", "wrong" if fault == "patch" else gw._PATCH)
        z.writestr("dsh/call_parameters_template.json", json.dumps(template))
        z.writestr("dsh/success.exit", "1" if fault == "exit" else "0")
        z.writestr("dsh/failure.exit", "1")
        z.writestr("dsh/samples_summary.json", json.dumps({"success": {"final": transcript()[-1]}}))
    monkeypatch.setattr(sys, "argv", ["replay", str(path)])
    assert dsh_replay.main() == (0 if fault == "none" else 2)
    std = capsys.readouterr()
    assert not std.err and "hidden" not in std.out and "最终答案" not in std.out
