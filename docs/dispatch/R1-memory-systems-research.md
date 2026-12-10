# 派发单 · R1 记忆系统技术调研（只读）

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`37f1594`
> 你的分支：`r1/memory-systems-research`　worktree：`../wt-r1`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-r1 -b r1/memory-systems-research 37f1594
cd ../wt-r1
```

## 1 · 先读

· `docs/research/R1-memory-systems-research.md` —— 本任务的完整要求与三条判据
· `docs/decisions/17_Core契约冻结_v1_20261203.md` —— 五类 Port 与八条不变量，做差距表时逐条对照
· `docs/stages/stage-2/STAGE2_PLAN.md` —— 知道现在已经做到哪

## 2 · 做什么

对 Mem0、Letta、LLMLingua 三个项目，产出四份文档到 `docs/research/`：

1 `01_架构与核心机制.md`
2 `02_与Cyrene差距表.md`（按 Port 与不变量逐条：已覆盖 / 缺 / 做法不同）
3 `03_复用与借鉴分级.md`（可直接复用 / 只借鉴设计 / 不采用 + 理由）
4 摘要写进 `04_Stage3改造建议.md`（每条：痛点 + 验证方式 + 引入方式）

每个项目必须核 LICENSE 原文与依赖重量，别凭印象。

## 3 · 允许改的路径

- `docs/research/**`（新建全部）
- `docs/deliveries/R1-交付说明.md`

## 4 · 禁止

- `src/`、`tests/`、`tools/`、`pyproject.toml` 一律不动
- 不往主环境装任何依赖（要实验就单独 venv，并写清）
- 不把别人的代码复制进仓库；引用标来源与许可证
- 不推 `main`

## 5 · 验收

- 四份文档齐全，差距表覆盖五类 Port + 八条不变量
- 每条建议都能对上三条判据（有痛点 / 可验证 / 不夺主权）
- `git status` 显示只新增 `docs/research/` 与交付说明

## 6 · 交付

必须真推远端：`git push -u origin r1/memory-systems-research`，并把 `git ls-remote` 输出贴进交付说明。
交付说明单独一次 `docs(deliveries)` 提交。
最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
