from __future__ import annotations

import json
import os
import time
import traceback
import uuid
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .state import Busy, Cancelled, directory, lease, read, replace, write_result


TaskHandler = Callable[["JobContext", dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class TaskDefinition:
    task_id: str
    display_name: str
    description: str
    handler: TaskHandler
    manages_render_slot: bool = False


@dataclass
class JobContext:
    project_root: Path
    task_id: str
    job_id: str
    output_dir: Path
    log_file: Path
    started_at: float = field(default_factory=time.time)
    attempt: str = field(default_factory=lambda: uuid.uuid4().hex)
    _status: dict = field(default_factory=dict, repr=False)

    def publish(self, state: str, message: str, **values: Any) -> None:
        if state != "running" and "waiting_for_slot" in self._status:
            self._status["waiting_for_slot"] = False
        self._status.update(values)
        self._status.update(job_id=self.job_id, task_id=self.task_id, attempt=self.attempt,
                            state=state, message=message, updated_at=time.time(),
                            started_at=self.started_at, pid=os.getpid())
        write_result(self.output_dir / "status.json", self._status)

    def check_cancel(self) -> None:
        if (self.output_dir / ("cancel-" + self.attempt)).exists():
            raise Cancelled("已在安全检查点取消，保留已完成的产物")

    def progress(self, completed: int, total: int, message: str, **details: Any) -> None:
        if not 0 <= completed <= total or total < 1:
            raise ValueError("进度超出范围")
        self.publish("running", message, completed=completed, total=total,
                     percent=round(100 * completed / total, 2), cancellable=True, details=details)
        self.check_cancel()

    def log(self, message: str, level: str = "INFO", **fields: Any) -> None:
        event = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "level": level,
            "job_id": self.job_id,
            "task_id": self.task_id,
            "message": message,
            "attempt": self.attempt,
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


def run_task(definition: TaskDefinition, project_root: Path, job_id: str, params: dict[str, Any]) -> int:
    folder = directory(project_root, job_id)
    folder.mkdir(parents=True, exist_ok=True)
    if (project_root / "logs").resolve() != project_root.resolve() / "logs":
        raise ValueError("日志目录不能重定向")
    if definition.task_id == "render_frames":
        for name in ("frames", "attempts", "manifest.sha256", "snapshot.blend"):
            target = folder / name
            if target.resolve() != target:
                raise ValueError("快照目录或文件不允许重定向")
    with lease(folder):
        previous = folder / "status.json"
        if previous.exists():
            prior = read(previous)
            if prior["state"] == "running":
                raise ValueError("任务非正常结束，请先执行 recover")
            if definition.task_id == "render_frames" or prior["task_id"] == "render_frames":
                if (definition.task_id != prior["task_id"] or
                        params.get("resume_attempt") != prior["attempt"]):
                    raise ValueError("快照任务编号已使用，必须从最新一次运行显式续跑")
        elif definition.task_id == "render_frames" and (
            "resume_attempt" in params or any((folder / name).exists() for name in
                                              ("manifest.json", "result.json", "frames", "snapshot.blend"))
        ):
            raise ValueError("缺少原始任务状态，不能覆盖或续跑")
        if definition.task_id == "render_frames" and (folder / "result.json").exists():
            # 已完成的尝试始终保存在 attempts 中，续跑期间不展示旧成功回执。
            last = read(folder / "result.json")
            if not (last["attempt"].isalnum() and last["attempt"] == prior["attempt"]):
                raise ValueError("历史运行编号不一致")
            if read(folder / "attempts" / (last["attempt"] + ".json")) != last:
                raise ValueError("历史回执不一致")
            # 不删除原记录。移动到同一尝试号下的已核对副本。
            replace(folder / "result.json", folder / "attempts" / (last["attempt"] + ".json"))
        context = JobContext(project_root, definition.task_id, job_id, folder,
                             project_root / "logs" / f"{job_id}.jsonl")
        return execute(context, definition, params)


@contextmanager
def render_slot(ctx: JobContext, *, on_wait=None):
    """Only selected heavy jobs share a lock, even across different project roots."""
    location = os.getenv("BLENDER_BACKEND_RENDER_SLOT")
    if not location:
        yield
        return
    slot = Path(location)
    if not slot.is_absolute() or not slot.is_dir() or slot.resolve() != slot:
        raise ValueError("渲染槽必须是已存在且未重定向的绝对目录")
    lock = slot / "render-slot.lock"
    if (slot == ctx.output_dir or lock.resolve() != lock or
            any((slot / name).exists() for name in ("status.json", "manifest.json", "worker.lock"))):
        raise ValueError("渲染槽不能复用任务目录或重定向锁文件")
    timeout = int(os.getenv("BLENDER_BACKEND_SLOT_TIMEOUT") or "600")
    if not 0 <= timeout <= 86400:
        raise ValueError("渲染槽等待秒数必须介于 0 和 86400 之间")

    deadline = time.monotonic() + timeout
    waiting = False
    with ExitStack() as stack:
        while True:
            ctx.check_cancel()
            if waiting and time.monotonic() >= deadline:
                raise TimeoutError("渲染槽超时，尚未执行任务")
            try:
                stack.enter_context(lease(slot, render=True))
                break
            except Busy as exc:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("渲染槽超时，尚未执行任务") from exc
                if not waiting:
                    ctx.publish("running", "等待共享渲染槽", cancellable=True, waiting_for_slot=True)
                    waiting = True
                    if on_wait:
                        on_wait()
                time.sleep(min(0.5, remaining))
        if waiting:
            ctx.publish("running", "已获得渲染槽", cancellable=False, waiting_for_slot=False)
        ctx.check_cancel()
        # Keep handler errors outside the retry loop. A handler must run at most once.
        yield


def execute(context: JobContext, definition: TaskDefinition, params: dict[str, Any]) -> int:
    context.publish("running", "任务开始", completed=0, total=None, percent=None,
                    cancellable=False)
    result = {
        "job_id": context.job_id, "task_id": definition.task_id, "attempt": context.attempt,
        "task_name": definition.display_name, "log_file": str(context.log_file),
        "output_dir": str(context.output_dir),
    }
    try:
        context.log("任务开始", task_name=definition.display_name)
        with nullcontext() if definition.manages_render_slot else render_slot(context):
            data = definition.handler(context, params)
        json.dumps(data, allow_nan=False)
        result.update(ok=True, state="completed", data=data)
    except Exception as exc:
        result.update(ok=False, state="cancelled" if isinstance(exc, Cancelled) else "failed",
                      error=str(exc), traceback=traceback.format_exc())
    result["elapsed_seconds"] = round(time.time() - context.started_at, 3)
    if definition.task_id == "render_frames":
        write_result(context.output_dir / "attempts" / (context.attempt + ".json"), result)
    write_result(context.result_path(), result)
    message = "任务完成" if result["ok"] else result["error"]
    context.publish(result["state"], message, cancellable=False,
                    percent=100 if result["ok"] else context._status.get("percent"))
    context.log(message, level="INFO" if result["ok"] else "ERROR",
                elapsed_seconds=result["elapsed_seconds"], result_file=str(context.result_path()))
    return 0 if result["ok"] else 1
