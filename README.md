# Blender 后台处理插件底座

在独立 Blender 进程中运行批处理任务，读取 JSON 参数，分任务保存日志与结果。支持 PowerShell、Unity 编辑器或命令行调用。

## 快速验证

在仓库根目录运行下列 PowerShell 命令。使用 Python 3 和 Blender 5.3.1 验证。启动器依次检查 -Blender、BLENDER_EXE、PATH 和 Windows 的 Blender 5.3 标准目录。运行以下样例前，若 Blender 不在 PATH 中，请先将环境变量 `BLENDER_EXE` 设为本机程序路径。

```powershell
$blender = $env:BLENDER_EXE
if (!$blender) { $blender = (Get-Command blender -CommandType Application).Source }
./scripts/run_task.ps1 -ListTasks
& $blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python examples/create_sample_assets.py
./scripts/run_task.ps1 -Task model_check_reset -Params examples/model_check_reset.sample.json -Blender $blender
./scripts/run_task.ps1 -Task texture_auto_mapping -Params examples/texture_auto_mapping.sample.json -Blender $blender
```

生成器在 examples 中创建或覆盖三个立方体 FBX 和一张渐变 PNG。请在干净目录运行。示例路径相对于仓库根目录。查看 `outputs/<job_id>/result.json` 的 `ok` 字段和产物。运行日志含本机路径，不要提交。

## 长任务

短任务仍按上面的命令运行。只有选择快照渲染时才需要保存场景副本。下面的命令在仓库根目录运行。

```powershell
python backend/jobs.py submit ./shot.blend --job shot01 --start 1 --end 48
python backend/jobs.py status shot01 --watch
python backend/jobs.py verify shot01
```

提交会等待场景打包和独立重开。成功后可以继续编辑原文件。`outputs/shot01/frames/` 保存逐帧图像。`verify` 检查完整性，缺帧或损坏时用 `python backend/jobs.py resume shot01 --wait`。进程异常消失时先用 `recover` 登记中断。

详见[快照与任务管理](docs/快照与任务管理.md)，包括只存快照、多层 EXR、取消、故障恢复、适用场景及回归测试。

## 跨项目安排重任务

同一台机器上，给争用同一块显卡或大内存的任务指定同一个空闲专用目录。只在启动重任务的进程中设置以下环境变量。每个独立启动窗口使用相同的绝对路径。

```powershell
$slot = Join-Path $env:LOCALAPPDATA 'BlenderBackend/render-slot'
[void][IO.Directory]::CreateDirectory($slot)
$env:BLENDER_BACKEND_RENDER_SLOT = $slot
$env:BLENDER_BACKEND_SLOT_TIMEOUT = '600'
python backend/jobs.py submit ./shot.blend --job shot02 --wait
```

- 已配置的任务共享专用目录内的 `render-slot.lock`。作业状态使用独立的 `worker.lock`。等待时可用 `status` 查看 `waiting_for_slot`，可用 `cancel` 取消。默认等待上限 600 秒，可设为 0 至 86400，0 表示忙时立即失败。超时不会自动重试。
- 内置帧任务先保存并独立重开快照。`snapshot` 不排渲染队。异步 `submit` 和 `resume` 在快照就绪后即可返回。发生争用时，后台进程卸载场景，获得锁后重新校验并打开快照。快照打包本身也消耗内存，大场景请错开提交。
- 轻任务在未设置变量的窗口照常并行。独立显卡可分配不同目录。勿使用任务输出目录、重定向目录或网络共享。不要在运行时删除锁文件。操作系统在进程退出时释放锁。
- 其他任务默认在执行任务函数前取得锁，请将场景加载、渲染和大对象分配放在任务函数内。等待期间 Blender 已启动，模块发现也已执行。这个选项不限制单个场景的内存，不控制未接入的程序。请避免大量进程同时进入等待。

## 接入

- 模型检查和贴图映射可直接使用样例。减面、安全处理与四边面重拓扑需要调用方提供脚本或引擎。详见[架构说明](docs/架构说明.md)。
- unity 目录提供 Unity 编辑器示例。在窗口填写底座目录和 Blender 路径，或设置 `BLENDER_BACKEND_ROOT` 和 `BLENDER_EXE`。只在 Editor 程序集使用。
- [小风游戏道具制作与验收](https://github.com/buer7593/xiaofeng-game-prop-production) 通过 `--tasks-root` 加载自带任务。配合其 `prop_tools.py` 使用时，将本仓放在自选工具箱目录的 `Unity/Blender后台处理插件底座` 下，用 `--toolbox` 指定工具箱目录。
- 任务脚本以本机权限执行。仅使用可信的任务和参数，不要将此命令行直接暴露为公共服务。

## 通用任务和本机扩展

- 任务及参数见[架构说明](docs/架构说明.md)。Python 宿主可通过 `backend/blender_backend/process_client.py` 的 `BlenderJob` 启动、轮询和取消自己的任务。
- 将可信的本机任务放在仓库根目录的 `tasks.local/<任务名>/task.py`，或将 `tasks.local` 链接到外部目录。该入口由 Git 忽略。任务发现会执行模块顶层代码，不能放入不可信文件。重名直接报错。
- 使用 `--tasks-root` 时仅加载指定目录。独立技能可自带任务，无需复制公共代码。Unity 客户端兼容 `ResolveBackendRoot(fallbackRoot)`，环境变量 `BLENDER_BACKEND_ROOT` 优先。

## 许可

自有代码和文档按 [MIT](LICENSE) 发布。Blender、Unity、外部引擎和输入素材适用各自的许可。
