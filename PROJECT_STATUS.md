# Cyrene Mind — Project Status

更新时间：2026-12-18
状态：**Stage 1–2 完成；Stage 3 进行中；离线评估与审核链停在 HOLD，生产运行路径未变。**

> 阅读提示：§1.1–§1.2 与 Stage 1–2 台账保留 12 月初原始口径；截至 2026-12-18 的可核实状态以新增的 **§1.3** 为准。旧章节未删，避免丢失历史证据。

## 1. 已确认事实

- 现有 Cyrene Memory 插件已持续运行并经历多轮重构。
- 现有记忆数据包括 L0/L1/L2、事件流、事实与向量等结构；最新盘点见 `docs/research/12_立项清单.md`，不要沿用更早的统计数字。
- `docs/research/06_架构方向与地基分层.md` 记录第一、第二层已完成；`docs/ops/PROGRESS_记忆重构.md` 曾写「第二层待开工」，已于 2026-12-01 统一并登记，见 `docs/research/14_文档冲突清理_20261201.md`。
- `cyrene-memory` 已从子模块改为独立公开仓库（GitHub `Lichfa0405/cyrene-memory`、Gitee `lcf-ego/cyrene-memory`）；`docs/archive/08_外审包_v2/cyrene-memory` 是历史快照。
- `token_observer` 是独立观测插件，不应修改被观测请求。
- 现有 `livingmemory.db` 已包含 profile/history、memory atoms、graph 与 FTS 等结构，需先盘点，不能默认重造。
- 原始对话数据为 JSON/JSONL，包含用户和助手双方完整对话；正式导入前仍需确认字段、工具调用记录与导出完整性。

## 1.1 开发基线（2026-12-01 14:30 实测，A 组核）

> 2026-12-03 11:30 更新：本节数字已过期，最新基线见 1.2。插件运行目录 HEAD 已从 `df39d6e` 推进到 `964036e`（三个提交：两段式召回 / 回填幂等 / 第四层事件向量化），三端同步口径不变。

- **权威源 = 运行目录 `/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory`**；本地 Gitea / GitHub / Gitee 三端均为镜像。Agent 一律从运行目录或 GitHub 镜像克隆，不得以任一远端为准。
- 插件运行目录 HEAD：`df39d6e`（main），工作区干净，`recall.py` / `extractor.py` 均已纳入 Git。
- 三端一致性（14:30 实测）：origin / gitee / local 全部指向 `df39d6e`。
- 主仓库（本工程档案）HEAD：`ae08bfd`；本轮文档更新后见 `git log -1`。
- 运行环境：AstrBot `4.29.4`，Python `3.12.14`（uv tool 环境），插件版本 `v2.1.2`（metadata.yaml 与 @register 一致）。
- 已完成修复：页面 API 隔离、GET→POST、SQL 参数化、库路径 resolve_db_path、max_chars 3500 对齐、配置元信息、运行时稳定性（查询向量缓存/冷却/超时 30s、后台任务 terminate、schema 版本闸门）、recall.py LIKE 转义（df39d6e）。
- 验收：12 项 12/12 通过，证据见 `docs/deliveries/验收记录_20261201_AstrBot侧.md`。
- 本仓库 `00`～`16` 号文档是研究档案与审查台账，可按日期引用作证据，但不作为当前进度依据。

## 1.1.1 历史基线（2026-12-01 12:30，已被上一节取代，保留备查）

- 本仓库 main 提交：见 `git log -1`；三端（本地 Gitea / GitHub / Gitee）内容一致。
- `cyrene-memory` 插件仓 HEAD：已从 `b685de0` 推进至 `df39d6e`，详见 1.1。
- **权威源是运行目录，三个远端都是镜像**；P0 缺失文件（recall.py / extractor.py）已于 b685de0 补入，后续在 df39d6e 完成通配符转义，详见 `docs/deliveries/15_AstrBot侧审查与修复台账_20261201.md`。
- 插件仓现为公开仓库，外部 Agent 可直接读 GitHub；历史快照见本仓库 `docs/archive/08_外审包_v2/`，引用时请注明来源。
- 仓库内 `00`～`15` 号文档是**研究档案与审查台账**，可按日期引用作证据，但不作为当前进度依据。

## 1.2 第一阶段验收台账（2026-12-03 实测）

| 编号 | 工作 | 结论 | 证据 |
|---|---|---|---|
| F-01 | 同步 Memory 子模块 | 完成 | 主仓库 `6fe5dd9`，gitlink → `964036e`，gitee/github 双端已推 |
| F-02 | 验证最新三项改动 | 完成 | 运行目录 `964036e` 工作区干净；tests 7/7 通过；embeddings 表 event 类 3011 条，最近向量时间与当轮对话同秒；工具输出 1227 条按设计跳过；两段式召回实测「重启」3 条、「代理」2 条全为正文命中、无摘要兜底 |
| F-03 | 归档与反思真实闭环 | 完成 | `reflection_batches` 12/12 committed（最近 2026-12-02 23:13）；`archive_batches` 3/3 committed（最近 2026-12-02 22:53）；三个 zip 的 payload_sha256 复算一致、各 50 行对 50 个 source_id |
| F-04 | 回滚与恢复验收 | 完成 | 演练 2026-12-03 13:36–13:40，systemd 独立单元执行：964036e→df39d6e 起服（旧版 13:37:26 打出 L1 召回/注入 2686 字符日志）→ 恢复 964036e 再起（新版 13:43:16 注入 2455 字符）→ 守护 unmask 并 active；最终版本 964036e、工作区干净。注：脚本内判定口径曾误用 `/proc/<pid>/fd` 查库句柄，给出假阴性，已改为看 `[Cyrene Memory]` 日志活动 |
| F-05 | 全仓库安全检查 | 完成 | 两仓库历史 + 工作树：无 github_pat_ / 私钥 / 手机号；sk- 仅存于 Cyrene-Mind 历史 `32b3e3c`（已被 `2e12a70` 脱敏）；学号存于 Cyrene-Mind 历史 2 提交、Memory 历史 `c09df0d`/`566c85c` 及工作树 `baseline_recall.py:37`（公开前需处理） |
| F-06 | 状态与契约冻结 | 完成 | 见 `docs/decisions/17_Core契约冻结_v1_20261203.md`（DTO/Ports/不变量/错误模型 + 八个待决问题的建议结论） |

补充：

· 回填补齐 22 条：hits 2836 → 2868（+32，与干跑预估一致），facts 仍 1034 条，二次干跑待处理 0。
· 回填前备份：`cyrene_memory.db.bak_before_backfill_20261203`（22MB）。
· payload 校验口径：存的是 rows 数组的 sha256，不是 zip 文件本身，勿用文件哈希比对。

## 1.3 截至 2026-12-18 可核实状态

> 核对对象：`/root/cyrene-dot-verify/mind`；远端核对为只读 `git ls-remote`。本机 git 工作区未修改生产代码。

### 1.3.1 仓库与分支基线

- **本地工作副本**：`main` = `e053e330fcfae5580cab304b16649bc54560533d`（只作为这份本地工作副本的状态记录）。
- **公开主线**：GitHub `Lichfa0405/cyrene-mind` 与 Gitee `lcf-ego/cyrene-mind` 的 `main` 均为 `e053e33`（2026-12-18 只读核对一致）。
- **round4 验收文档分支**：`origin/agent/dsh/commitment-round4` = `1d288d5`（仅验收记录，基于 `e053e33`）。
- **旧镜像副本**：`/root/_public_repos/Cyrene-Mind`（`cyrene-mind-private`）`main` = `764b48b`（2026-12-09，脱敏历史镜像，不是当前公开主线）。
- **dot 草稿链**：以公开 `main` 为根 `e053e33 → 5768dc5 → 5ae06a2`，之后分叉：
  - 审核/证据链：`5ae06a2 → fce6c8b → b177df7`；
  - 公开候选 #4：`5ae06a2 → 99c2cc0`（HOLD，未并入审核链）；
  - PR #7：`b177df7 → 31de352`；
  - PR #8：`b177df7 → 922c8f9`。
- **PR #7/#8 关系**：共同父提交为 `b177df7`，二者是兄弟分支；`31de352` 不是 `922c8f9` 的祖先，`922c8f9` 也不包含 `31de352` 的改动。

### 1.3.2 承诺系统（round4）

- 代码提交：`e053e33`（`agent/dsh/commitment-round4`，基于 `90f9bf4`）；改动 `src/cyrene_mind/application/commitment.py`、`src/cyrene_mind/application/service.py`、`tests/test_commitment_intake.py`。
- 独立验收记录：`1d288d5` 的 `experiments/dsh-continuity/ROUND4_ACCEPTANCE.md`（2026-12-10，DSH）。
- 结论：**Core 层独立验收通过，提交待审**。定向套件 17/17 passed；等价 `make check` 中 `pytest` 780 passed、`mypy src` 0 issues；`ruff check .` 18 errors 经干净基线对照均为既有问题、补丁零新增。
- 边界：验证使用临时 SQLite，未触碰生产；**真机 AstrBot 宿主内端到端流程未验证**，未合并。不能把本项写成「真机实机验收通过」。

### 1.3.3 英语项目 QQ 试点

- 集成提交：`538bedc6756329eb04a4fe0cdae67849c4f47a50`（`pilot/qq-integration-r4`，基于生产基线 `4eca110`；处理 7 处冲突，新增白名单回归 3 项）。
- 隔离实机复验回执：`/root/cyrene-english-pilot/DELIVERY_QQ_538bedc/RECEIPT_QQ_R4_538bedc.md`（2026-12-17 00:08 CST）。自动化套件 3+4+6+8+16 通过；WSL 隔离环境真实 QQ 私聊三项（正控发送、待发撤销、授权服务不可用）通过；随后恢复原插件与配置，当时生产未动。
- 灰度上线：`ROLLOUT_QQ_538bedc/CANARY_PLAN_QQ_538bedc.md` 限定只对指定 QQ 私聊启用闸门；`cutover_result.log` 于 2026-12-17 10:48–10:49 记录 `CUTOVER_OK`；`restart_result.log` 11:01:32 记录 `RESTART_DONE`，8765/6185/6199 监听正常。canary 环境文件、systemd drop-in 与独立库 `/root/cyrene-prod/data/pilot_projects_qq_canary.db` 均存在（2026-12-18 核查）。
- 当前边界：两处运行目录是 `4eca110` 工作树叠加未提交的 `538bedc` 补丁，不是干净 `538bedc` HEAD；ChatUI 换窗与全量启用验收未完成，现有目录未见切流后三项金丝雀复验的独立回执归档（canary 库内有 7 条 share_events）。

### 1.3.4 受监督迭代演练（PR #7）

- 提交：`31de352`（`dot/supervised-iteration-rehearsal-20261215`，PR #7，父 `b177df7`，与 PR #8 平级）。
- 内容：离线监督闸门、状态账本、进程重启续接、暂停/回退演练与文档；不提供真实派发、宿主启动、生产部署或自动批准入口。
- 真实候选状态：`eval/supervised_execution/receipt.json` 为 `failed`（候选提交为空、测试为空）；`evidence.json` 的 `executed=false`；原工单 `cyrene-supervised-scorer-01` v1 因当时没有可用执行环境，未检出、未落盘、未提交、未跑测试。审核结论为 **HOLD**，不能据此试用或合并。
- 本轮测试：在 `mind-pr7`（`31de352`）运行新增的 3 个测试文件，53 passed + 29 subtests；PR 描述称全套 1005 tests + 29 subtests。真实宿主、Cyrene 直接派发、生产均为 `NOT_RUN`。

### 1.3.5 公开候选 #4（HOLD）与 PR #8

- 候选 #4：`99c2cc0`（父 `5ae06a2`）；只新增 `eval/evidence_candidate.py`、`eval/evidence_dev.py`、`tests/test_evidence_candidate.py`，未应用、未合并。
- 审核包：提交 `b177df7`（`docs/REVIEW_PACK.md`、`eval/results/review_hold/review.json` 等），冻结审核卡结果：
  - `verdict=hold`、`applied=false`、`proposal=null`、`release_ready=false`、`blind_status=not_run`、`reason=zero_nominees`。
  - 开发集 100 题：76 → 92（+16），新增全部是应拒答题（refusal 0 → 16）；专项 16 题：8 → 16。
  - 已公开旧回归集 12 题：8 → 9（改善 2、退步 1）；退步发生在 update 切片（1 → 0）：放映会同时更新开场时间和地点，候选只保留新时间、删掉新场地，丢失一条必要证据。
  - 新盲评尚未开始：`disclosed_audit/blind_seal.json` 只封存材料并记录 `not_run/zero_nominees`，没有盲题或盲评分；旧 128 题只是熟题复核，不能写成独立盲测。审核卡有效期至 `2026-12-22T00:01:59Z`，到期或证据变化即失效。
- PR #8：`922c8f9`（`dot/annotated-scorer-recovery-20261215`，父 `b177df7`，与 PR #7 平级，**不包含 #7**）；改 `eval/proposal_replay.py` 并新增 `tests/test_proposal_forbidden_evidence.py`，使明确禁返证据命中时判错，正常未标注 replay 行为不变；本轮 `mind-pr8` 定向测试 13 passed。属于离线 opt-in 评分器修复，不改检索、默认运行时或宿主。

### 1.3.6 待负责人拍板

- PR #7 建议留作演练证据，不合并；PR #8 的离线评分器修复单列保存，是否并入离线评估链需拍板，且不能当作运行时上线。
- 首轮隔离实机验收推荐候选提交：`922c8f9`（PR #8，最新且含禁返证据评分修正；**不含 PR #7**）。若验收监督闭环，需另行批准把 PR #7 与 #8 组合成独立审阅提交。
- 实机启动前待确认：测试实例、允许的账号/主体、执行方、可改文件、超时、费用上限；未获批准不启动、不合并。

## 2. 已确定的方向

- 纯 Python Core + Host Adapters。
- 第一阶段采用模块化单体，不先拆独立服务。
- 数据层 / 决策层 / 接入层作为第一版实现分层。
- 现有记忆插件采取绞杀式迁移，保持旧系统可运行。
- 先做契约与测试，再并行实现互不冲突的模块。
- 自主行动先限制在内部认知与内部状态更新；任何外部副作用先人工确认。

## 3. 未决事项（不得由 Agent 擅自拍板）

| ID | 问题 | 临时策略 |
|---|---|---|
| D-001 | 第二宿主先接 DSH 还是 Copilot？ | 先把 Host Port 定义好；暂不实现第二宿主 |
| D-002 | Core 先在 AstrBot 进程内还是独立常驻？ | 先同进程模块化单体；不阻止未来迁移 |
| D-003 | 对话原文以 AstrBot history 为真相源，还是 Core 自存？ | 先建立 SourceRef/导入适配，不做破坏性迁移 |
| D-004 | `cyrene_memory.db` 与 `livingmemory.db` 合并还是择一？ | 只读盘点、映射和差异报告；不合库 |
| D-005 | 后台整理预算与调度策略？ | 默认关闭后台 LLM 任务；先定义预算配置接口 |
| D-006 | 原始聊天 JSONL 的确切 Schema？ | 先做样本剖析和 Schema 草案，不假定字段名 |
| D-007 | 身份核心、人格状态、关系状态的可变边界？ | 先定义只读模型与变更提案，不开放自动写核心身份 |

## 4. 阶段路线（Stage 1–4）

> 本节及以下 Stage 清单保留 12-04 口径；2026-12-18 最新核实状态与待拍板事项见 §1.3。

> 命名统一（2026-12-03）：文档里原来的「第一阶段」= Stage 1，「Phase 1」= Stage 2，两者不是同一个阶段。以后一律用 Stage 编号，避免 Agent 误读。

| Stage | 内容 | 状态 |
|---|---|---|
| Stage 1 | 工程准备与验收（原「第一阶段」/ 原 Phase 0） | 已完成，见 1.2 台账 |
| Stage 2 | Core 最小闭环（原 Phase 1） | 已完成（DoD 五条全部有结论，2026-12-04） |
| Stage 3 | 数据迁移与多宿主（原 Phase 2） | 进行中（W0–W5 已验收，迁移第一批已落盘；剩接线与第二宿主） |
| Stage 4 | 认知、目标与人格演化（原 Phase 3） | 后续 |

### Stage 1 — 工程地基（已完成）
- [x] 建立项目索引、状态、Agent 规则。
- [x] 完成资产登记和仓库可访问性审计。
- [x] 固定 Python 版本、格式化、类型检查、测试命令。
- [x] 定义领域模型、Ports、错误模型和事件信封（契约 v1 冻结，见 `docs/decisions/17_Core契约冻结_v1_20261203.md`）。
- [x] 确认公共契约后再发第一批并行编码任务（契约已采纳，八条决议 v1 见 `docs/decisions/19_八问决议_20261203.md`）。

### Stage 2 — Core 最小闭环（已完成，2026-12-04）
- [x] 纯 Python 包可安装、可导入（S2-00）。
- [x] Memory/Identity/Event Port 可由 Fake Adapter 实现（S2-02）。
- [x] 记录、召回、读取 Profile 三条路径有单元测试（S2-03）。
- [x] AstrBot Adapter 仅做薄封装，旧插件仍可独立回滚（S2-04a/04b）。
- [x] 新旧实现进行 shadow comparison，不立即切主链路（S2-05b）。
- [x] DoD 五条全部有结论：四条通过，第四条「附条件通过」并在验收报告 §8.1 披露 service 层组合幂等缺口
      该缺口已于 2026-12-04 由 S3-00 补上，变异测试验证。
- [x] 真机换包回滚演练跑过（`drills/换包演练方案.md`，覆盖→重启→复查三段全绿）。

### Stage 3 — 迁移与第二宿主（进行中）
- [x] W0 还债：S3-00 service 层组合幂等 + 边界守卫测试。
- [x] W1 只读盘点：S3-10 两库 schema 与规模（`docs/migration/01`–`05`），内容级映射未做。
- [x] W2 抽取与去重：S3-01 抽取入口、S3-02 内容哈希预去重。
- [x] W3 排序与预算：S3-03 混合召回与 source_refs 出口门、S3-04 字符预算裁剪。
- [x] W4 巩固与版本：S3-05 离线巩固规划器、S3-06 Profile 版本并发检测。
- [x] W5 迁移执行（2026-12-04 21:59 完成第一批）：抽取 5197 条（event_stream 4929 + l2 223 + l0 45），
      导入正式库 `/root/astrbot-data/data/cyrene_mind/core.db`，得 events 4929 / memories 268 / refs 268；
      独立对账（计数、逐表差集、268 条回源逐字）全过，评测回归无退化，见 `docs/deliveries/19_S3-22迁移执行单.md`。
- [x] S4-01 前置已消解：FTS 无缺口——`memory_atoms` 非 forgotten 3055 条 = FTS 3055 条，
      差额 515 条是 forgotten 原子，本就不该进索引，不回填（2026-12-04 复核）。
- [ ] 接入第二宿主，验证 Core 与宿主解耦（D-001 未决：先 DSH 还是 Copilot）。
- [ ] 七个应用层模块**尚未接入 Service 与真实存储**：迁移脚本直接写 store，走的是旁路；接线是下一批主任务。
- [ ] 读取层脱敏已进 main（令牌/学号遮蔽），但**写入侧仍原样存储**，脱敏只护默认读取路径。

### Stage 4 — 认知与演化
- [ ] 逐步实现目标、反思、动机、情绪趋势和人格演化提案。
- [ ] 先提案、评估、版本化、人工批准，再写入稳定人格状态。
- [ ] 后台认知必须有预算、并发、超时、暂停和审计。

## 5. 历史阻塞项（均已解决，保留备查）

1. ~~Gitee 子模块 403~~ → 已解除。子模块已推到 `964036e`，主仓库 gitlink 同步（`6fe5dd9`），双端可读。
2. ~~`docs/archive/08_外审包_v2` 快照不能代替最新子模块~~ → 仍成立，但已不影响：所有 Agent 一律从 `cyrene-memory` 子模块或独立仓库取，快照仅作历史证据。
3. ~~第二层状态文档不一致~~ → 已于 2026-12-01 统一，见 `docs/research/14_文档冲突清理_20261201.md`。
4. ~~未确认本仓库纳入所有自研代码与资产~~ → Stage 1 已完成资产盘点与第三方登记。

> 注意：F-05 的「完成」指内部工程验收通过，**不等于公开发布安全审查通过**。`baseline_recall.py` 的学号与两个历史提交仍需在公开前处理，见 `docs/ops/18_公开前检查清单.md`。

## 6. 本周验收目标

不是做出“看起来完整”的空架子，而是达到：
- 新 Core 包可安装、可导入；
- Ports 和 DTO 有文档与测试；
- 每个 Agent 任务有边界、输入、输出和验收标准；
- 旧插件与生产数据库未被改动；
- 至少一条 Fake Repository 流程跑通。

## 7. 2026-12-01 20:50 进度更新

- [x] A 组九件全部完成；八个自研插件补上 MIT LICENSE，A 组清零。
- [x] B 组两轮产出归档至 `docs/archive/20_B组产出_v2_20261201/`（B1–B7 + SUMMARY_v2 + A 组六条复核）。
- [x] 归档状态机与反思批次机已合入 main（230c48f）并上线，单进程运行，重启后无 ERROR。
- [ ] 首次真实反思的 claim→committed 待自然触发（阈值 10，当前未反思 6 条）。
- [ ] 首次真实归档切片待 raw_logs 达 100（当前 91 条）。
- [x] 五份待拍板决策已记录（docs/decisions/决策记录_第五轮_20261201.md），第 9 节已写入 AGENT_RULES。

- [x] Embedding 降级六种场景补测通过（21 号文档），发现维度不校验的隐患；回滚包完整性演练通过，真机换包待批。
