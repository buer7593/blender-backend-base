"""本机后台任务控制。查看状态不启动 Blender，也不导入项目扩展。"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

from blender_backend.frames import Sequence, manifest
from blender_backend.process_client import BlenderJob
from blender_backend.state import directory, lease, read, recover, request_cancel, status


ROOT = Path(__file__).resolve().parents[1]


def executable(value):
    path = value or os.getenv("BLENDER_EXE") or shutil.which("blender")
    if path:
        return Path(path).resolve(strict=True)
    if os.name == "nt":
        standard = Path(os.environ["ProgramFiles"]) / "Blender Foundation/Blender 5.3/blender.exe"
        if standard.is_file():
            return standard
    raise ValueError("请传入 --blender 或设置 BLENDER_EXE")


def launch(args):
    resume = args.action == "resume"
    if resume:
        folder = directory(ROOT, args.job)
        with lease(folder):
            state = read(folder / "status.json")
            if state["task_id"] != "render_frames":
                raise ValueError("此任务没有声明帧续跑能力")
            if state["state"] == "running":
                raise ValueError("工作进程中断，请先显式 recover")
            manifest(folder)
            params = {"resume_attempt": state["attempt"]}
    else:
        folder = directory(ROOT, args.job or "frames_" + uuid.uuid4().hex)
        params = {"scene": str(args.scene.resolve(strict=True)), "format": args.format,
                  "snapshot_only": args.action == "snapshot"}
        for key in ("start", "end", "step"):
            if getattr(args, key) is not None:
                params[key] = getattr(args, key)

    job = BlenderJob(executable(args.blender), ROOT, "render_frames", params,
                     job_id=folder.name, resume=resume, builtin=True)
    if args.wait or args.action == "snapshot":
        # Only asynchronous submissions can return before process exit.
        job.wait()
    else:
        # 提交成功前必须确认当前子进程已完成快照，不借用历史状态。
        while job.poll() is None:
            if (folder / "status.json").is_file():
                state = read(folder / "status.json")
                if (state["pid"] == job.process.pid and state["state"] == "running"
                        and state.get("snapshot_sha256") and state["attempt"] != params.get("resume_attempt")):
                    return state
            time.sleep(0.05)
    if job.process.returncode:
        detail = ""
        if (folder / "status.json").exists():
            current = status(folder)
            if current["pid"] == job.process.pid:
                detail = current["message"]
        raise RuntimeError(f"{job.job_id} {detail}，请查 {job.log_path}")
    return job.result()


def dispatch(args):
    if args.action in ("submit", "snapshot", "resume"):
        return launch(args)
    if args.action == "list":
        rows = []
        for path in (ROOT / "outputs").glob("*/status.json"):
            try:
                folder = directory(ROOT, path.parent.name)
                current = read(folder / "status.json")
                if current.get("job_id") == folder.name and "updated_at" in current:
                    rows.append(current)
            except (OSError, ValueError):
                continue
        rows.sort(key=lambda row: row["updated_at"], reverse=True)
        return [status(directory(ROOT, row["job_id"])) for row in rows[:args.limit]]
    folder = directory(ROOT, args.job)
    if args.action == "verify":
        with lease(folder):
            data = manifest(folder)
            return Sequence(folder, data).verify()
    return {"cancel": request_cancel, "recover": recover, "status": status}[args.action](folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("submit", "snapshot", "resume", "verify", "status", "recover", "cancel", "list"):
        command = commands.add_parser(name)
        if name in ("submit", "snapshot"):
            command.add_argument("scene", type=Path)
            command.add_argument("--job")
            for option in ("start", "end", "step"):
                command.add_argument("--" + option, type=int)
            command.add_argument("--format", choices=["png", "exr"], default="png")
        elif name == "list":
            command.add_argument("--limit", type=int, default=20)
        else:
            command.add_argument("job")
        if name == "status":
            output = command.add_mutually_exclusive_group()
            output.add_argument("--watch", action="store_true", help="每秒输出状态直到结束或失联")
            output.add_argument("--watch-changes", action="store_true", help="每秒检查，仅在状态变化时输出")
        if name in ("submit", "snapshot", "resume"):
            command.add_argument("--blender")
            command.add_argument("--wait", action="store_true")

    args = parser.parse_args()
    try:
        result = dispatch(args)
        if args.action == "status" and (args.watch or args.watch_changes):
            previous = None
            while result["state"] == "running" and result["worker_active"]:
                if args.watch or result != previous:
                    print(json.dumps(result, ensure_ascii=False), flush=True)
                    previous = result
                time.sleep(1)
                result = dispatch(args)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["state"] == "completed" else 1
        print(json.dumps(result, ensure_ascii=False))
        return 1 if isinstance(result, dict) and result.get("ok") is False else 0
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
