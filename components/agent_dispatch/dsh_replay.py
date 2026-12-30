"""Offline verification of a redacted HOST-07 ZIP. Never extract, run or print its content."""

import json
import sys
import zipfile
from pathlib import Path

from .dsh_gateway import _ARGS, _OUTPUT_LIMIT, _PATCH, Rejected, _answer, _object


def replay(path):
    if Path(path).stat().st_size > 4 * 1024 * 1024:
        raise Rejected
    with zipfile.ZipFile(path) as bundle:
        names = bundle.namelist()
        if len(names) != len(set(names)):
            raise Rejected

        def read(name):
            with bundle.open("dsh/" + name) as f:
                data = f.read(_OUTPUT_LIMIT + 1)
                if len(data) > _OUTPUT_LIMIT:
                    raise Rejected
                return data

        template = _object(read("call_parameters_template.json").decode())
        if (
            template["command"] != ["dsh", *_ARGS]
            or template["patch_template"] != _PATCH
            or read("model_patch_template.yml") != _PATCH.encode()
        ):
            raise Rejected
        good, bad = read("success_raw.jsonl"), read("failure_raw.ndjson")
        if read("success.exit").strip() != b"0" or read("failure.exit").strip() != b"1":
            raise Rejected
        summary = _object(read("samples_summary.json").decode())
        if _answer(good, 0) != summary["success"]["final"]["text"]:
            raise Rejected
        final = _object(bad.decode().splitlines()[-1])
        if (
            final.get("type") != "final"
            or final["reason"]["kind"] != "error"
            or final["reason"]["error"]["code"] != "MISSING_CREDENTIAL"
        ):
            raise Rejected
        for data, code in ((bad, 1), (bad, 0), (good, 1)):
            try:
                _answer(data, code)
            except Rejected:
                continue
            raise Rejected


def main():
    try:
        if len(sys.argv) != 2:
            raise Rejected
        replay(sys.argv[1])
    except Exception:
        print(json.dumps({"replay": "rejected"}))
        return 2
    print(json.dumps({"replay": "passed", "accepted": 1, "rejected": 3}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
