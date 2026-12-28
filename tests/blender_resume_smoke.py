"""用用户指定的低成本测试场景验证真实帧复用。只改本次新建的任务。"""
import argparse
import hashlib
import json
import os
import tempfile
import time
import subprocess
import sys
import uuid
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("--blender")
    parser.add_argument("--exercise-slot", action="store_true", help="实测持锁时异步提交、取消与续跑")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    runner = root / "backend/jobs.py"
    job = "smoke_" + uuid.uuid4().hex
    folder = root / "outputs" / job
    executable = ["--blender", args.blender] if args.blender else []

    env = None

    def run(*command, code=0):
        result = subprocess.run([sys.executable, "-B", runner, *command], capture_output=True, env=env)
        if result.returncode != code:
            raise RuntimeError(result.stderr.decode(errors="replace") or result.stdout)
        return json.loads(result.stdout)

    def require(condition, message):
        if not condition:
            raise RuntimeError(f"{job}: {message}")

    require(not folder.exists(), "测试目录已存在")
    if args.exercise_slot:
        sys.path.insert(0, str(runner.parent))
        from blender_backend.state import lease

        def until(predicate):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                current = run("status", job)
                if predicate(current):
                    return
                require(current["state"] == "running" and current["worker_active"], "后台提前退出")
                time.sleep(0.1)
            raise TimeoutError(f"{job} 状态超时")

        with tempfile.TemporaryDirectory() as tmp:
            slot = Path(tmp).resolve()
            env = dict(os.environ, BLENDER_BACKEND_RENDER_SLOT=str(slot),
                       BLENDER_BACKEND_SLOT_TIMEOUT="20")
            with lease(slot, render=True):
                queued = run("submit", args.scene.resolve(), "--job", job,
                             "--start", "1", "--end", "3", *executable)
                require(queued["snapshot_sha256"] and queued["state"] == "running", "提交未确认快照")
                until(lambda state: state.get("waiting_for_slot"))
                run("cancel", job)
                until(lambda state: state["state"] == "cancelled")
                require(run("verify", job, code=1)["pending"] == [1, 2, 3], "排队期间不应出帧")
                resumed = run("resume", job, *executable)
                require(resumed["attempt"] != queued["attempt"], "续跑误用旧状态")
                until(lambda state: state.get("waiting_for_slot"))
            until(lambda state: state["state"] == "completed")
            env = None
        print("PASS queued submit, cancellation, snapshot reuse and resume")
    else:
        receipt = run("snapshot", args.scene.resolve(), "--job", job, "--start", "1", "--end", "3",
                      *executable)
        require(receipt["data"]["snapshot_only"], "没有生成独立快照")
        run("resume", job, "--wait", *executable)
    require(run("verify", job)["verified"] == 3, "初次渲染失败")
    first, second, third = [folder / "frames" / f"{i:07d}.png" for i in (1, 2, 3)]
    require(all(f.resolve() == f for f in (first, second, third)), "测试帧发生路径重定向")

    def stamp():
        return first.stat().st_mtime_ns, hashlib.sha256(first.read_bytes()).hexdigest()

    before = stamp()
    second.rename(folder / "removed.png")
    third.rename(folder / "original.png")
    with third.open("xb") as image:
        image.write(b"damaged")
    require(run("verify", job, code=1)["pending"] == [2, 3], "未能识别错误帧")
    fixed = run("resume", job, "--wait", *executable)["data"]
    require(fixed["rendered"] == 2 and fixed["reused"] == 1, "补帧数量有误")
    require(stamp() == before, "完好帧被改动")
    require(run("resume", job, "--wait", *executable)["data"]["rendered"] == 0, "重复渲染")
    print(job, run("verify", job))


if __name__ == "__main__":
    main()
