# 派发单 · S2-04b AstrBot Shadow 比对

> 自包含派发单：拿到就能开工，不需要问背景。
> 仓库：Cyrene-Mind（私有）　基准 Commit：`f9a25e7`
> 你的分支：`s2/04b-astrbot-shadow`　你的 worktree：`../wt-s2-04b`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s2-04b -b s2/04b-astrbot-shadow f9a25e7
cd ../wt-s2-04b
```

`<GITEE_TOKEN>` 由派单人单独提供，不要写进提交、日志或任何文件。
环境：Python 3.12；`pip install -e ".[dev]"` 装开发工具，包本体零运行时依赖。

## 1 · 并行约定

同时开工的还有一份，文件归属是切开的。你只碰自己那几行路径，别人的文件只读；
发现别人接口不够用，写进交付说明，不自己改。

## 2 · 你要做什么

在已合入的映射层之上，做「并行跑、只比对、不接管」的 Shadow 适配。只新增两个文件，另可在已有文档里追加一节。

1 `src/cyrene_mind/adapters/astrbot_shadow.py`（新建）
　· 输入：一条 AstrBot 消息 dict（用 `astrbot_mapping.to_event_envelope` 转 DTO）
　· 调用 `MemoryApplicationService.recall()`，把结果与旧插件给出的候选结果各自成串比对
　· 产出差异记录（结构化 dict 或日志行），**只留内存或日志，不落生产库**
2 异常隔离（硬约束）
　· 只隔离 Shadow 链路自身：转换 / 召回 / 比对三个阶段各自捕获异常
　· **不得**捕获或改写旧插件自身的异常
　· 捕获后写结构化日志：异常类型、发生阶段、累计计数；计数可查询
　· Shadow 出任何问题，旧链路必须照常工作
3 不变量第 7 条：召回结果缺 `source_refs` 时不得输出（ADR-0002 裁决一）
4 提供 `disable()` / 开关，写清怎么关掉 shadow
5 `docs/adapters_astrbot.md` 追加一节「Shadow Mode 怎么跑、怎么关」

## 3 · 允许改的路径

- `src/cyrene_mind/adapters/astrbot_shadow.py`（新建）
- `tests/test_astrbot_shadow.py`（新建）
- `docs/adapters_astrbot.md`（追加一节）
- `docs/deliveries/S2-04b-交付说明.md`（新建）

## 4 · 禁止改的路径

- `adapters/astrbot_mapping.py`、`adapters/fakes.py`、`application/service.py`
- `errors.py`、`domain/models.py`、`application/ports.py`
- `tests/test_integration.py`（S2-05b 负责填实）
- 运行中的插件目录 `/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory` —— 全程只读
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q
ruff check .
mypy src
```

必须覆盖：字段映射后可召回、Core 抛异常时旧链路不受影响、差异记录格式可解析、
缺 `source_refs` 的命中被丢弃、`disable()` 后不再执行比对。

## 6 · 交付（必须落成文件）

写 `docs/deliveries/S2-04b-交付说明.md`，随分支提交，六节同 S2-03。
最后一条消息只报三行：分支名、提交哈希、交付说明路径。
提交信息格式：`feat(adapters): AstrBot Shadow 比对与异常隔离`。
