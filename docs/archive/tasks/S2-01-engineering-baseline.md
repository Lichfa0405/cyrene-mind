# S2-01 · 工程基线：安装、测试、静态检查

状态：ready
基准 Commit：`720fbcb`

## 目标
让这个包能被新环境一次装起来、一条命令跑测试。目标不是配置齐全，而是「换一台机器也能复现」。

## 非目标
不引入 CI 平台；不加与 Stage 2 无关的脚手架；不改业务代码。

## 前置依赖
无，可与 S2-00 并行。

## 输入资料
· 现有 `pyproject.toml`
· `src/cyrene_mind/` 目录结构
· `tests/`

## allowed_paths（只可改这些）
· `pyproject.toml`
· `Makefile`（可选）
· `README.md`（只加「如何安装与测试」一节）

## protected_paths（禁止修改）
· `src/cyrene_mind/**` 下的业务代码
· 运行中的插件目录

## 实现要求
1 `pip install -e .` 在干净 venv 里可用；声明 Python 版本与运行时依赖（当前应为零依赖）。
2 `pytest -q` 一条命令跑完；`ruff check .` 与 `mypy src` 可运行（未配置则配上，规则宽松起步）。
3 README 写清三条命令：安装、测试、静态检查。
4 记录实测的 Python 版本与结果。

## 验收标准
· 新建 venv → 安装 → 测试三步全部成功，输出贴进交付说明
· `ruff` 与 `mypy` 退出码 0（或明确列出豁免项与理由）

## 交付格式
提交哈希、变更文件、三条命令的实测输出、Python 版本。

## 风险与回滚
若安装需要联网下载依赖：优先去掉依赖，而不是加代理配置。
