from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Iterable

from .job import TaskDefinition


def discover_tasks(tasks_root: Path) -> dict[str, TaskDefinition]:
    tasks: dict[str, TaskDefinition] = {}
    if not tasks_root.exists():
        return tasks

    for task_file in sorted(tasks_root.glob("*/task.py")):
        module_name = f"blender_backend_task_{task_file.parent.name}"
        spec = importlib.util.spec_from_file_location(module_name, task_file)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        definition = module.register()
        if not isinstance(definition, TaskDefinition):
            raise TypeError(f"{task_file} register() did not return TaskDefinition")
        if definition.task_id in tasks:
            raise ValueError(f"Duplicate task id: {definition.task_id}")
        tasks[definition.task_id] = definition

    return tasks


def format_task_list(tasks: Iterable[TaskDefinition]) -> str:
    lines = []
    for task in tasks:
        lines.append(f"{task.task_id}\t{task.display_name}\t{task.description}")
    return "\n".join(lines)
