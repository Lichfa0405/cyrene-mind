"""Local offline worker and short-lived CLI clients using the existing job store."""
import argparse
import asyncio
import fcntl
import json
import os
import signal
import sqlite3
import stat
import sys
from contextlib import contextmanager
from pathlib import Path

from .synthetic import create, initialize, private_dir


@contextmanager
def worker_slot(root: Path):
    """Only one worker per demo directory. The OS releases the lock on exit."""
    fd = os.open(root / "worker.lock", os.O_RDWR | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


async def serve(root: Path) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    with worker_slot(root) as acquired:
        if not acquired:
            raise BlockingIOError
        app = create(root)
        waiter = asyncio.create_task(stop.wait())
        try:
            app.start()
            worker = app.scheduler.task
            if worker is None or worker.done():
                raise RuntimeError
            print('{"started":true,"mode":"synthetic-only"}', flush=True)
            await asyncio.wait((worker, waiter), return_when=asyncio.FIRST_COMPLETED)
            if not stop.is_set() or not app.scheduler.healthy:
                raise RuntimeError
        finally:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            await app.close()


def command(root: Path, args: argparse.Namespace) -> dict:
    """Never start the scheduler in a client, including during status queries."""
    app = create(root)
    store = app.scheduler.store
    if args.op == "status":
        with worker_slot(root) as acquired:
            busy = not acquired
        return {"worker_lock_held": busy, "counts": store.stats()}
    if args.op == "jobs":
        return {"jobs": store.list(page=args.page)}
    if args.op == "submit":
        prepared = app.prepare_job({
            "request_id": args.request_id, "scope_id": "demo",
            "question": "合成项目选了什么方案？是否已上线？",
        })
        return store.submit(prepared["request_id"], prepared, prepared["fingerprint"],
                            prepared["timeout"])
    if args.op == "cancel":
        return store.cancel(args.job_id)
    job = store.get(args.job_id)
    result = None
    if job.get("run_id"):
        try:
            result = app.archive.read(job["run_id"])
        except KeyError:
            # A queued job may be cancelled before its run is archived.
            pass
    return {**job, "result": result}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, required=True)
    sub = parser.add_subparsers(dest="op", required=True)
    sub.add_parser("init-demo")
    sub.add_parser("serve").add_argument("--synthetic-only", action="store_true", required=True)
    sub.add_parser("status")
    sub.add_parser("jobs").add_argument("--page", type=int, default=1)
    sub.add_parser("submit").add_argument("request_id")
    for op in ("detail", "cancel"):
        sub.add_parser(op).add_argument("job_id")
    args = parser.parse_args()
    root = args.state.absolute()
    os.umask(0o077)
    try:
        if args.op == "init-demo":
            initialize(root)
            print('{"initialized":true,"mode":"synthetic-only"}')
            return 0
        private_dir(root)
        if args.op == "serve":
            asyncio.run(serve(root))
            return 0
        if args.op == "jobs" and args.page < 1:
            raise ValueError
        result = command(root, args)
        print(json.dumps({"mode": "synthetic-only", "data": result}, ensure_ascii=False))
        return 0
    except BlockingIOError:
        print("worker already active", file=sys.stderr)
    except (KeyError, ValueError):
        print("invalid state or rejected request", file=sys.stderr)
    except (OSError, RuntimeError, sqlite3.Error):
        print("runtime unavailable; check status before resubmission", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
