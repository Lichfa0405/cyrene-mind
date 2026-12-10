# 派发单 · S2-01 工程基线

> 这张单子是自包含的：拿到就能开工，不需要再问背景。
> 仓库：Cyrene-Mind（私有）
> 基准 Commit：`c23ec78`
> 你的分支：`s2/01-engineering-baseline`　你的 worktree：`../wt-s2-01`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s2-01 -b s2/01-engineering-baseline c23ec78
cd ../wt-s2-01
```

`<GITEE_TOKEN>` 由派单人单独提供，不要写进任何提交、日志或文件。

环境：Python 3.12。这个包应当**零运行时依赖**，不要为了图方便引入第三方库。

## 1 · 先读这三份（只读，别改）

- `docs/stages/stage-2/STAGE2_PLAN.md` —— 第二阶段的完成定义与非目标
- `docs/archive/tasks/README.md` —— 看板与通用约束
- `docs/archive/tasks/S2-01-engineering-baseline.md` —— 你的任务书，本单子的细则都以它为准

## 2 · 你要做什么

让这个包在新环境里一次装起来、一条命令跑测试。目标是「换一台机器也能复现」，不是配置齐全。

1 安装：干净的 venv 里 `pip install -e .` 必须成功；`pyproject.toml` 里声明 Python 3.12 与运行时依赖（结论应是零依赖）。
2 测试：`pytest -q` 一条命令跑完。
3 静态检查：`ruff check .` 与 `mypy src` 能跑（没配就配上，规则宽松起步，先能跑再收紧）。
4 `README.md` 只加一节「如何安装与测试」，写清三条命令。
5 记录实测的 Python 版本与结果。

## 3 · 允许改的路径

- `pyproject.toml`
- `Makefile`（可选）
- `README.md`（只加安装与测试一节）

## 4 · 禁止改的路径

- `src/cyrene_mind/**` 下的业务代码
- `tests/**` 的既有用例
- 运行中的插件目录 `/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory` —— 全程只读
- `main` 分支

## 5 · 验收（必须自己跑过再交）

```
python3.12 -m venv /tmp/v-s201 && . /tmp/v-s201/bin/activate
pip install -e .
pytest -q
ruff check .
mypy src
```

四条都要有输出。若 `ruff` / `mypy` 有豁免项，列出来并说明理由。

## 6 · 交付

> 交付说明必须写成文件：`docs/deliveries/<任务号>-交付说明.md`，随分支提交，不要只在会话里口述。
> 文件里写六节：提交哈希与分支、变更文件清单、验收命令与输出、未解决问题、回滚说明、与派发单的差异。


提交到 `s2/01-engineering-baseline`，**不合并、不推 main**。交回来四样：

1 提交哈希与分支名
2 变更文件清单
3 上面四条命令的实测输出 + Python 版本
4 未解决问题 + 回滚说明

提交信息格式：`chore(build): 工程基线与质量命令`。

注意：如果安装需要联网下依赖，优先**去掉依赖**，而不是加代理配置。
