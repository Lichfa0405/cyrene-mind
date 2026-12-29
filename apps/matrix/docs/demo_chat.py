"""Linux only. Requires a trusted checkout of cyrene-memory and its test dependencies."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def verify(port, token):
    from test_chat import ChatTest
    client = ChatTest()
    client.port, client.token = port, token
    msg = client.message()
    code, result = client.api("send", msg)
    assert code == 200 and result["reply"] == "收到"
    original = client.api("history", {"room": msg["room"]})
    assert [x["role"] for x in original[1]["history"]] == ["user", "assistant"]
    new = client.api("new", {})[1]["rooms"][-1]
    assert client.api("history", {"room": new})[1]["history"] == []
    assert client.api("history", {"room": msg["room"]}) == original
    print("PASS send, history, new room, reopen")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("memory_root", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without Python optimization")
    tests = args.memory_root.resolve() / "tests"
    if not (tests / "test_standalone_http.py").is_file():
        parser.error("Memory HTTP fixture missing")
    sys.path[:0] = [str(ROOT / "tests"), str(tests)]
    os.environ.update(CYRENE_MODEL_API_KEY="fixture-only", NO_PROXY="*", no_proxy="*")
    import test_standalone_http as memory
    from test_chat import serving, make_server
    from aggregator import MatrixAggregator

    with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
        base = Path(temp)
        fixture = stack.enter_context(contextlib.closing(memory.model.__wrapped__(base)))
        cfg, _, _, _ = next(fixture)
        data = base / "data"
        host = stack.enter_context(memory.run_local(data, cfg))
        binding = base / "binding.json"
        binding.write_text(json.dumps(dict(owner_user_id="fixture-owner", token=host.token,
                                           port=int(host.origin.split(":")[-1]))))
        binding.chmod(0o600)
        token = secrets.token_urlsafe(32)
        server = make_server(host="127.0.0.1", port=0, static_dir=ROOT / "frontend",
                             aggregator=MatrixAggregator(data, cfg), token=token,
                             chat_config=binding, secure_cookie=True)
        port = stack.enter_context(serving(server))
        if args.check:
            verify(port, token)
        else:
            if not sys.stdout.isatty():
                parser.error("Use an interactive terminal for demo credentials")
            print(f"http://127.0.0.1:{port}/#chat\nTemporary Matrix login: {token}")
            input("Press Enter to stop and discard temporary data. ")


if __name__ == "__main__":
    main()
