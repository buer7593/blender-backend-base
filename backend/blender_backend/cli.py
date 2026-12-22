from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .job import make_job_id, run_task
from .registry import discover_tasks, format_task_list


def parse_blender_args() -> list[str]:
    argv = sys.argv
    if "--" in argv:
        return argv[argv.index("--") + 1 :]
    return argv[1:]


def load_params(path: Path | None, inline_json: str | None) -> dict[str, Any]:
    if path is not None:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    if inline_json:
        return json.loads(inline_json)
    return {}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run reusable Blender background tasks.")
    parser.add_argument("--project-root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--tasks-root")
    parser.add_argument("--task")
    parser.add_argument("--job-id")
    parser.add_argument("--params")
    parser.add_argument("--params-json")
    parser.add_argument("--list-tasks", action="store_true")
    args = parser.parse_args(parse_blender_args())

    project_root = Path(args.project_root).resolve()
    tasks_root = Path(args.tasks_root).resolve() if args.tasks_root else project_root / "tasks"
    tasks = discover_tasks(tasks_root)
    # 显式的技能任务目录保持独立；本机扩展不能替换公共任务。
    if not args.tasks_root:
        local = discover_tasks(project_root / "tasks.local")
        duplicates = sorted(tasks.keys() & local.keys())
        if duplicates:
            raise ValueError(f"Duplicate task ids: {duplicates}")
        tasks.update(local)

    if args.list_tasks:
        print(format_task_list(tasks.values()))
        return 0

    if not args.task:
        parser.error("--task is required unless --list-tasks is used")
    if args.task not in tasks:
        known = ", ".join(sorted(tasks)) or "none"
        raise SystemExit(f"Unknown task: {args.task}. Known tasks: {known}")

    params_path = Path(args.params).resolve() if args.params else None
    params = load_params(params_path, args.params_json)
    job_id = args.job_id or make_job_id(args.task)
    return run_task(tasks[args.task], project_root, job_id, params)


if __name__ == "__main__":
    raise SystemExit(main())
