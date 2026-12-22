"""可在普通 Python 中复查的快照与帧凭据，不加载 bpy。"""
from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

from .state import read, write_result


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def fingerprint(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def interval(start: int, end: int, step: int) -> range:
    if any(type(x) is not int for x in (start, end, step)):
        raise ValueError("帧号和步长必须是整数")
    if not -1048574 <= start <= end <= 1048574 or step < 1:
        raise ValueError("帧范围或步长无效")
    return range(start, end + 1, step)


def manifest(folder: Path) -> dict:
    data = read(folder / "manifest.json")
    if data["job_id"] != folder.name or data["schema"] != 1:
        raise ValueError("快照任务编号或版本不符")
    if fingerprint(data) != (folder / "manifest.sha256").read_text(encoding="ascii").strip():
        raise ValueError("任务清单已变化")
    snap = folder / "snapshot.blend"
    if snap.resolve() != snap or digest(snap) != data["snapshot_sha256"]:
        raise ValueError("场景快照已变化")
    interval(*data["range"])
    return data


class Sequence:
    def __init__(self, folder: Path, data: dict):
        self.folder = folder
        self.frames = interval(*data["range"])
        self.binding = fingerprint(data)
        self.extension = data["format"]
        if self.extension not in ("png", "exr"):
            raise ValueError("未知输出格式")
        self.path = folder / "frames"
        if self.path.resolve() != self.path:
            raise ValueError("帧目录不能重定向")

    def image(self, frame: int) -> Path:
        return self.path / f"{frame:07d}.{self.extension}"

    def describe(self, frame: int, path: Path) -> dict:
        if path.resolve() != path or not path.is_file() or path.stat().st_size < 32:
            raise ValueError("无效的帧文件")
        with path.open("rb") as stream:
            header = stream.read(24)
            if self.extension == "png":
                stream.seek(-12, 2)
                if (header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR"
                        or min(struct.unpack(">II", header[16:])) == 0
                        or stream.read()[4:8] != b"IEND"):
                    raise ValueError("PNG 头、尺寸或尾部错误")
            elif header[:4] != b"\x76\x2f\x31\x01":
                raise ValueError("EXR 头错误")
        return {"frame": frame, "file": self.image(frame).name, "size": path.stat().st_size,
                "sha256": digest(path), "manifest_sha256": self.binding}

    def valid(self, frame: int) -> dict | None:
        path = self.image(frame)
        try:
            saved = read(path.with_suffix(".json"))
            if saved == self.describe(frame, path):
                return saved
        except (FileNotFoundError, ValueError):
            pass
        return None

    def verify(self, *, save=False, check=None) -> dict:
        records, missing = [], []
        for frame in self.frames:
            if check:
                check()
            record = self.valid(frame)
            if record is None:
                missing.append(frame)
            else:
                records.append(record)
        if save and not missing:
            write_result(self.folder / "frames.json", {"manifest_sha256": self.binding, "frames": records})
        return {"ok": not missing, "total": len(self.frames), "verified": len(records),
                "pending": missing, "manifest_sha256": self.binding}
