# Agent Task Board

任务状态：`backlog` → `ready` → `assigned` → `review` → `accepted` / `rework`。

每个任务必须：
- 有唯一 ID；
- 有明确输入与基准 Commit；
- 指定 `allowed_paths` 与 `protected_paths`；
- 写清依赖、交付物、验收标准；
- 一个 Agent 一个 Worktree；
- 不允许 Agent 自行扩大任务范围。

---

## Stage 3 · 数据迁移与记忆机制升级（当前看板）

基准 Commit：`f653bf2`　总体目标：见 `docs/stages/stage-3/STAGE3_PLAN.md`　调研输入：`docs/research/r2/`

| Task | 类型 | 依赖 | 波次 | 目标 | 状态 |
|---|---|---|---|---:|---|
| S3-00 | 还债 | Stage 2 §8.1 | W0 | service 层组合幂等 + 边界守卫 | **accepted**（93a47f4，变异三项全捕获） |
| S3-10 | 只读盘点 | 无 | W1 | 两库 schema / 规模 / 质量 | **accepted**（051a131，数据级由验收方在宿主补齐） |
| S3-01 | 抽取入口 | 无 | W2 | 规则优先抽取，LLM 可选 | **accepted**（c84aa47，含验收方加实守卫） |
| S3-02 | 预去重 | 无 | W2 | 归一化 + sha256，只出决策 | **accepted**（e4f64a0） |
| S3-03 | 混合召回 | 无 | W3 | 三路打分融合 + source_refs 出口门 | **accepted**（d16a706） |
| S3-04 | 字符预算 | 无 | W3 | 硬上限 + pinned + token 不切断 | **accepted**（d0aff32） |
| S3-05 | 离线巩固 | 无 | W4 | promote/archive/keep 可重放规划 | **accepted**（2c7ee4c） |
| S3-06 | Profile 版本并发 | 无 | W4 | 属性级版本戳与冲突报告 | **accepted**（f653bf2） |
| S3-20 | 接线 | S3-01～06 | W5 | 七个应用层模块接入 Service 与存储 | not_started |
| S3-21 | 评测 harness | S3-20 | W5 | 100 题 + 证据召回，可证伪「记得更好」 | not_started |
| S3-22 | 小批量迁移 | 用户批准 | W6 | 迁移 + 回滚演练 | blocked（需批准） |

派发顺序：W0–W4 已全部收口；下一批先开 S3-20（接线）与 S3-21（评测），S3-22 等用户批准。
前置：S4-01（FTS 495 条回填）应在 S3-22 之前完成。

---

## Stage 2 · Core 最小闭环（已收口，保留备查）

基准 Commit：`0e5836c`（Stage 2 收口）　总体目标：见 `docs/stages/stage-2/STAGE2_PLAN.md`

| Task | 类型 | 依赖 | 波次 | 目标 | 状态 |
|---|---|---|---|---:|---|
| S2-00 | 契约实现 | 契约 v1 | 1 | 错误模型落地 + 契约测试 + Ports 核验 | **accepted**（63e6a5b） |
| S2-01 | 工程基线 | 无 | 1 | 安装、pytest、ruff、mypy 可复现 | **accepted**（1a264c9） |
| S2-02 | 测试替身 | S2-00 ✅ | 2a | Fake Repository / Clock / 夹具 / 失败注入 | **accepted** |
| S2-03 | 核心用例 | S2-00、S2-02 | 2 | record / recall / get_profile 与失败语义 | **accepted**（843f7fb） |
| S2-04 | 宿主适配 | S2-03 | 3 | AstrBot Shadow Mode，不接管回复 | **accepted**（04a/04b） |
| S2-05 | 集成验收 | S2-02 ～ S2-04 | 3 | 端到端 + 回滚验证 + DoD 核对 | **accepted**（0e5836c，DoD 五条全有结论） |

---

## Stage 1 历史任务（已完成，不再分发）

保留作证据，不要把这些重新派给 Agent。

| Task | 目标 | 结论 |
|---|---|---|
| T-001 | 资产盘点 | 已完成，见 `docs/research/12_立项清单.md` |
| T-002 | cyrene-memory 与 08 快照差异 | 已完成 |
| T-003 | livingmemory.db 结构与重叠 | 已完成 |
| T-004 | JSONL Schema 与导入指标 | 已完成 |
| T-005 | 冻结 DTO / Ports | **已完成**（契约 v1），Stage 2 不重复做架构设计 |
| T-006 | Core 最小闭环 | 由 S2-03 / S2-04 / S2-05 承接 |
| T-007 | AstrBot Adapter | 由 S2-04 承接 |
| T-008 | 历史数据导入工具 | 移交 Stage 3，不进 Stage 2 |

---

## 通用约束

- 公共接口（DTO / Ports / 错误模型 / 不变量）只有 Contract Owner 能改。
- 任何任务不得修改运行中的插件目录 `/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory`。
- 不得直接提交 `main`，一律走 `s2/<编号>-<短名>` 分支 + 独立 worktree。
- 交付必须附：提交哈希、变更文件清单、测试输出、未解决问题、回滚说明。
