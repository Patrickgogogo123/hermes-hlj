#!/usr/bin/env python3
"""Keep one HLJ Worker task alive across an unexpected Worker exit."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1]
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

import store


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--max-restarts", type=int, default=2)
    parser.add_argument("--restart-delay", type=float, default=2.0)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--operation-id", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--worker-script", required=True)
    parser.add_argument("worker_args", nargs=argparse.REMAINDER)
    return parser.parse_args()


def main() -> int:
    args = _args()
    worker_args = list(args.worker_args)
    if worker_args[:1] == ["--"]:
        worker_args = worker_args[1:]
    command = [sys.executable, args.worker_script, *worker_args]
    restarts = 0
    while True:
        completed = subprocess.run(command, check=False)
        task = store.get_task(args.db, args.task_id)
        # A normal Worker completion or handled failure has already finalized
        # the task. Never duplicate its messages by launching it again.
        if task is None or task.get("status") != "running":
            return completed.returncode
        if restarts >= max(0, args.max_restarts):
            store.fail_task(
                args.db,
                args.task_id,
                args.operation_id,
                "WORKER_CRASHED",
                f"Worker 进程异常退出，已自动重启 {restarts} 次仍未完成。",
            )
            return completed.returncode or 1
        restarts += 1
        store.requeue_crashed_worker(
            args.db,
            args.task_id,
            args.operation_id,
            f"Worker 异常退出（exit={completed.returncode}），正在自动重启第 {restarts} 次。",
        )
        time.sleep(max(0.2, args.restart_delay))


if __name__ == "__main__":
    raise SystemExit(main())
