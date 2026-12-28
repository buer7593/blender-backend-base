"""Non-Unity host adapter for the existing Blender task/result protocol."""
import json
import os
import subprocess
import uuid
from pathlib import Path

from .state import directory


class BlenderJob:
    def __init__(self, blender, root, task, params, *, job_id=None, resume=False, builtin=False):
        self.root = Path(root).resolve()
        executable = Path(blender).resolve()
        runner = self.root / 'backend' / 'run_blender_task.py'
        if not executable.is_file() or not runner.is_file():
            raise FileNotFoundError('找不到 Blender 或后台底座入口')
        self.job_id = job_id or 'host_' + uuid.uuid4().hex
        self.directory = directory(self.root, self.job_id)
        if resume:
            if not (self.directory / "status.json").is_file():
                raise ValueError("没有可用的任务状态")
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

    def result(self):
        code = self.poll()
        if code is None:
            raise RuntimeError('任务仍在运行')
        result_path = self.directory / 'result.json'
        if not result_path.is_file():
            raise RuntimeError('后台异常退出（代码 %s），日志：%s' % (code, self.log_path))
        result = json.loads(result_path.read_text(encoding='utf-8'))
        if code != 0 or not result.get('ok') or result.get('attempt') != self.status().get('attempt'):
            raise RuntimeError(result.get('error', '后台失败') + '\n日志：' + str(self.log_path))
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
