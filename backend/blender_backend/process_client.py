"""Non-Unity host adapter for the existing Blender task/result protocol."""
import json
import os
import subprocess
import uuid
from pathlib import Path

from .state import directory, read


class BlenderJob:
    def __init__(self, blender, root, task, params, *, job_id=None, resume=False, builtin=False):
        self.root = Path(root).resolve()
        executable = Path(blender).resolve()
        runner = self.root / 'backend' / 'run_blender_task.py'
        if not executable.is_file() or not runner.is_file():
            raise FileNotFoundError('找不到 Blender 或后台底座入口')
        self.task = task
        self.job_id = job_id or 'host_' + uuid.uuid4().hex
        self.directory = directory(self.root, self.job_id)
        self._previous_attempt = None
        if resume:
            status_path = self.directory / "status.json"
            if not status_path.is_file():
                raise ValueError("没有可用的任务状态")
            prior = read(status_path)
            if not isinstance(prior, dict):
                raise ValueError("任务状态格式无效")
            previous_attempt = prior.get("attempt")
            if not isinstance(previous_attempt, str) or not previous_attempt:
                raise ValueError("任务状态缺少运行标识")
            if isinstance(params, dict) and "resume_attempt" in params:
                if params["resume_attempt"] != previous_attempt:
                    raise ValueError("续跑标识与当前任务状态不符")
            elif task == "render_frames" and isinstance(params, dict) and not params:
                params = {"resume_attempt": previous_attempt}
            self._previous_attempt = previous_attempt
        else:
            self.directory.mkdir(parents=True)
        prefix = uuid.uuid4().hex + "-" if resume else ""
        param_file = self.directory / (prefix + "params.json")
        param_file.write_text(json.dumps(params, ensure_ascii=False), encoding='utf-8')
        self.log_path = self.directory / (prefix + 'process.log')
        self._log = self.log_path.open('wb')
        command = [str(executable), '--background', '--factory-startup', '--disable-autoexec', '--threads', '4',
                   '--python-exit-code', '1', '--python', str(runner), '--',
                   '--project-root', str(self.root), '--task', task,
                   '--job-id', self.job_id, '--params', str(param_file)]
        if builtin:
            command += ["--tasks-root", str(self.root / "tasks")]
        try:
            self.process = subprocess.Popen(command, stdout=self._log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        except Exception:
            self._log.close()
            raise

    def wait(self):
        """Block until exit without repeatedly checking status files or timers."""
        code = self.process.wait()
        self._log.close()
        return code

    def poll(self):
        result = self.process.poll()
        if result is not None:
            self._log.close()
        return result

    def _matches_current_run(self, result, current):
        attempt = result.get('attempt')
        return (
            isinstance(attempt, str) and bool(attempt)
            and attempt != self._previous_attempt
            and current.get('attempt') == attempt
            and type(current.get('pid')) is int and current.get('pid') == self.process.pid
            and result.get('job_id') == current.get('job_id') == self.job_id
            and result.get('task_id') == current.get('task_id') == self.task
        )

    def result(self):
        code = self.poll()
        if code is None:
            raise RuntimeError('任务仍在运行')
        result_path = self.directory / 'result.json'
        if not result_path.is_file():
            raise RuntimeError('后台异常退出（代码 %s），日志：%s' % (code, self.log_path))
        result = read(result_path)
        current = self.status()
        if not isinstance(result, dict) or not isinstance(current, dict):
            raise RuntimeError('后台回执格式无效\n日志：' + str(self.log_path))
        matched = self._matches_current_run(result, current)
        if code != 0:
            if matched and result.get('error'):
                raise RuntimeError(str(result['error']) + '\n日志：' + str(self.log_path))
            raise RuntimeError('后台异常退出（代码 %s），日志：%s' % (code, self.log_path))
        if (not matched or result.get('ok') is not True
                or result.get('state') != 'completed' or current.get('state') != 'completed'):
            if matched and result.get('error'):
                raise RuntimeError(str(result['error']) + '\n日志：' + str(self.log_path))
            raise RuntimeError('后台回执与本次运行不符\n日志：' + str(self.log_path))
        return result

    def status(self):
        from .state import status
        if not (self.directory / "status.json").exists():
            return {"state": "starting" if self.poll() is None else "interrupted",
                    "job_id": self.job_id}
        return status(self.directory)

    def request_cancel(self):
        from .state import request_cancel
        return request_cancel(self.directory)

    def cancel(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        self._log.close()
