"""用用户指定的低成本测试场景验证真实帧复用。只改本次新建的任务。"""
import argparse
import hashlib
import json
import subprocess
import sys
import uuid
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("--blender")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    runner = root / "backend/jobs.py"
    job = "smoke_" + uuid.uuid4().hex
    folder = root / "outputs" / job
    executable = ["--blender", args.blender] if args.blender else []

    def run(*command, code=0):
        result = subprocess.run([sys.executable, "-B", runner, *command], capture_output=True)
        if result.returncode != code:
            raise RuntimeError(result.stderr.decode(errors="replace") or result.stdout)
        return json.loads(result.stdout)

    def require(condition, message):
        if not condition:
            raise RuntimeError(f"{job}: {message}")

    require(not folder.exists(), "测试目录已存在")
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
