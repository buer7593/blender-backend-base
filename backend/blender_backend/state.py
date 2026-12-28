"""跨进程状态文件。只有持有运行锁的进程可以推进任务状态。"""
from __future__ import annotations

import errno
import json
import os
import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


class Busy(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


def directory(root: Path, job_id: str) -> Path:
    if not re.fullmatch(r"[\w-][\w.-]{0,127}", job_id) or job_id.endswith("."):
        raise ValueError("无效的任务编号")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])", job_id.split(".")[0]):
        raise ValueError("不能使用设备名作为任务编号")
    path = root.resolve() / "outputs" / job_id
    if path.resolve() != path:
        raise ValueError("任务目录不能重定向")
    return path


def _retry_permission(operation):
    # Windows 上替换状态文件和并发读取可能短暂互斥。最多等 300 ms。
    for retry in range(6):
        try:
            return operation()
        except PermissionError:
            if retry == 5:
                raise
            time.sleep(0.02 * (retry + 1))


def read(path: Path) -> dict:
    if os.name == "nt" and path.name == "status.json":
        text = _retry_permission(lambda: path.read_text(encoding="utf-8"))
    else:
        text = path.read_text(encoding="utf-8")
    return json.loads(text)


def replace(src: Path, dst: Path) -> None:
    _retry_permission(lambda: os.replace(src, dst))


def write_result(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     delete=False, suffix=".tmp") as f:
        tmp = Path(f.name)
        try:
            json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def lease(folder: Path, *, render=False):
    # 文件保留，内核在进程退出时释放锁，无需删除锁文件或猜测 PID。
    lock = folder / ("render-slot.lock" if render else "worker.lock")
    with lock.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if render and exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            raise Busy("任务正在运行或运行锁不可用") from exc
        yield


def status(folder: Path) -> dict:
    state = read(folder / "status.json")
    if state["state"] == "running":
        state["cancel_requested"] = (folder / ("cancel-" + state["attempt"])).exists()
        try:
            with lease(folder):
                # 状态读取和获取锁之间，原进程可能已正常提交终态。
                state = read(folder / "status.json")
                if state["state"] == "running":
                    state["worker_active"] = False
                    state.pop("waiting_for_slot", None)
        except Busy:
            state["worker_active"] = True
    return state


def request_cancel(folder: Path) -> dict:
    current = status(folder)
    if current["state"] != "running" or not current["worker_active"]:
        raise ValueError("没有运行中的任务")
    if not current["cancellable"]:
        raise ValueError("此任务未声明可取消的检查点")
    if not re.fullmatch(r"[a-f0-9]{32}", current["attempt"]):
        raise ValueError("运行标识不合法")
    (folder / ("cancel-" + current["attempt"])).touch()
    return status(folder)


def recover(folder: Path) -> dict:
    with lease(folder):
        current = read(folder / "status.json")
        if current["state"] != "running":
            return current
        current.pop("waiting_for_slot", None)
        receipt = folder / "result.json"
        result = read(receipt) if receipt.exists() else {}
        if result.get("attempt") == current["attempt"]:
            current["state"] = result["state"]
            current["message"] = result.get("error", "已找到终态回执")
        else:
            current.update(state="interrupted", message="工作进程已退出，未自动重启")
            if current["task_id"] == "render_frames" and re.fullmatch(r"[a-f0-9]{32}", current["attempt"]):
                attempts = folder / "attempts"
                if attempts.resolve() != attempts:
                    raise ValueError("历史目录不能重定向")
                path = attempts / (current["attempt"] + ".json")
                if not path.exists():
                    write_result(path, dict(current, ok=False, cancellable=False))
        current.update(updated_at=time.time(), cancellable=False)
        write_result(folder / "status.json", current)
        return current
