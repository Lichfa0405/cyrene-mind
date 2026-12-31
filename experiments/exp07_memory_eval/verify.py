"""一条命令复验：环境信息 + 合成样例契约检查 + 全部单元测试。"""
from __future__ import annotations

import platform
import sys
import unittest
from pathlib import Path

from . import memory_eval as me

HERE = Path(__file__).resolve().parent
SAMPLES_DIR = HERE / "samples"


def main() -> int:
    print("EXP-07 memory eval verification (synthetic data, offline, stdlib only)")
    print(f"python={sys.version.split()[0]} platform={platform.platform()}")
    dataset = me.load_json(SAMPLES_DIR / "dataset.json")
    replies = me.load_jsonl(SAMPLES_DIR / "replies.jsonl")
    review_replies = me.load_jsonl(SAMPLES_DIR / "review_replies.jsonl")
    me.validate_samples(dataset, replies)
    me.validate_replies(dataset, review_replies)
    print(f"dataset questions={len(dataset)} replies={len(replies)} review_replies={len(review_replies)}")
    print(f"dataset sha256={me.sha256_file(SAMPLES_DIR / 'dataset.json')}")
    print(f"replies sha256={me.sha256_file(SAMPLES_DIR / 'replies.jsonl')}")

    loader = unittest.TestLoader()
    suite = loader.loadTestsFromName("experiments.exp07_memory_eval.test_memory_eval")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(
        f"summary: total={result.testsRun} "
        f"failed={len(result.failures)} errors={len(result.errors)} "
        f"skipped={len(result.skipped)}"
    )
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
