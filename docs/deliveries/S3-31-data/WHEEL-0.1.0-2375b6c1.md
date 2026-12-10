# Core wheel 首版交付记录（0.1.0 @ 2375b6c1）

| 项 | 值 |
| --- | --- |
| 源码提交（完整 SHA） | `2375b6c1a4747b6595184f8200501b781e114b90` |
| 检出方式 | `git worktree add /tmp/core-wheel 2375b6c1`（工作树干净，无未跟踪改动） |
| 构建命令 | `uv build --wheel --out-dir /tmp/wheels .`（`setuptools>=68`，`--no-deps` 等价） |
| 构件文件名 | `cyrene_mind-0.1.0-py3-none-any.whl`，79 612 字节 |
| 构件 SHA-256 | `853110496258a4955f6e71b274da26bcf53777c42471089f74f61a83d3d42959` |
| 包内容 | 29 个文件，仅 `cyrene_mind/` + `dist-info`，无 `tests/`、`eval/`、`docs/`、历史快照 |
| 构建环境 | uv 0.12.12，Python 3.12.14，隔离 venv `/tmp/buildenv` |

## 隔离安装验收（全新 venv，未挂工作区）

- `uv venv /tmp/wheeltest --python 3.12` + `uv pip install <wheel>`
- `cyrene_mind.__file__` → `/tmp/wheeltest/lib/python3.12/site-packages/cyrene_mind/__init__.py`（**site-packages 导入**）
- `sys.path` 中**不含**工作区 `…/记忆系统重构/src`
- `importlib.metadata.version("cyrene-mind")` → `0.1.0`
- `from cyrene_mind.application.service import MemoryApplicationService` → 通过
- `from cyrene_mind.adapters.astrbot_shadow import …` 所需模块均在包内；`cyrene_mind.runtime.composition` 导出 `Runtime` / `PipelineConfig` / `MemoryApplicationService` / `FixedClock`

## 备注

- 版本号固定 `0.1.0`，两次构建无法靠版本号区分，**以源码 SHA + wheel SHA-256 为唯一标识**。
- 本记录只证明包可在隔离环境导入；未安装进运行中的 AstrBot，未改配置、未重载、未启用。Shadow 保持关闭。
- 回滚构件即本 wheel 文件（同 SHA 可直接重装）。
