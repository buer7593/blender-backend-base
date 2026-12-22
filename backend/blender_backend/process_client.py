"""Non-Unity host adapter for the existing Blender task/result protocol."""
import json
import os
import subprocess
import uuid
from pathlib import Path


class BlenderJob:
    def __init__(self, blender, root, task, params):
        self.root = Path(root).resolve()
        executable = Path(blender).resolve()
        runner = self.root / 'backend' / 'run_blender_task.py'
        if not executable.is_file() or not runner.is_file():
            raise FileNotFoundError('找不到 Blender 或后台底座入口')
        self.job_id = 'host_' + uuid.uuid4().hex
        self.directory = self.root / 'outputs' / self.job_id
        self.directory.mkdir(parents=True)
        param_file = self.directory / 'params.json'
        param_file.write_text(json.dumps(params, ensure_ascii=False), encoding='utf-8')
        self.log_path = self.directory / 'process.log'
        self._log = self.log_path.open('wb')
        command = [str(executable), '--background', '--factory-startup', '--disable-autoexec', '--threads', '4',
                   '--python-exit-code', '1', '--python', str(runner), '--',
                   '--project-root', str(self.root), '--task', task,
                   '--job-id', self.job_id, '--params', str(param_file)]
        try:
            self.process = subprocess.Popen(command, stdout=self._log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        except Exception:
            self._log.close()
            raise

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
        if code != 0 or not result.get('ok'):
            raise RuntimeError(result.get('error', '后台失败') + '\n日志：' + str(self.log_path))
        return result

    def cancel(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        self._log.close()
