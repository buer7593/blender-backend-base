from __future__ import annotations

import json
import os
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


TaskHandler = Callable[["JobContext", dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class TaskDefinition:
    task_id: str
    display_name: str
    description: str
    handler: TaskHandler


@dataclass
class JobContext:
    project_root: Path
    task_id: str
    job_id: str
    output_dir: Path
    log_file: Path
    started_at: float = field(default_factory=time.time)

    def log(self, message: str, level: str = "INFO", **fields: Any) -> None:
        event = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "level": level,
            "job_id": self.job_id,
            "task_id": self.task_id,
            "message": message,
        }
        event.update(fields)
        line = json.dumps(event, ensure_ascii=False)
        print(line, flush=True)
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        with self.log_file.open("a", encoding="utf-8") as writer:
            writer.write(line + "\n")

    def result_path(self) -> Path:
        return self.output_dir / "result.json"


def make_job_id(task_id: str) -> str:
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    suffix = str(os.getpid())
    return f"{timestamp}_{task_id}_{suffix}"


def write_result(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def run_task(definition: TaskDefinition, project_root: Path, job_id: str, params: dict[str, Any]) -> int:
    output_dir = project_root / "outputs" / job_id
    log_file = project_root / "logs" / f"{job_id}.jsonl"
    context = JobContext(
        project_root=project_root,
        task_id=definition.task_id,
        job_id=job_id,
        output_dir=output_dir,
        log_file=log_file,
    )

    context.log("任务开始", task_name=definition.display_name)
    try:
        context.output_dir.mkdir(parents=True, exist_ok=True)
        task_result = definition.handler(context, params)
        elapsed = round(time.time() - context.started_at, 3)
        result = {
            "ok": True,
            "job_id": job_id,
            "task_id": definition.task_id,
            "task_name": definition.display_name,
            "elapsed_seconds": elapsed,
            "log_file": str(log_file),
            "output_dir": str(output_dir),
            "data": task_result,
        }
        write_result(context.result_path(), result)
        context.log("任务完成", elapsed_seconds=elapsed, result_file=str(context.result_path()))
        return 0
    except Exception as exc:
        elapsed = round(time.time() - context.started_at, 3)
        result = {
            "ok": False,
            "job_id": job_id,
            "task_id": definition.task_id,
            "task_name": definition.display_name,
            "elapsed_seconds": elapsed,
            "log_file": str(log_file),
            "output_dir": str(output_dir),
            "error": str(exc),
            "traceback": traceback.format_exc(),
        }
        write_result(context.result_path(), result)
        context.log("任务失败", level="ERROR", elapsed_seconds=elapsed, error=str(exc), result_file=str(context.result_path()))
        return 1
