# 资产盘点与组件选型初筛 · 2026-12-26

[决策依据](../vision/decisions.md) · [工程设计](architecture-v0.1.md) · [首轮实验](mvp-0.md)

**建议先复用现有事件、任务、来源引用和桥接回归。第一轮不增加常驻服务。** 当前最缺的是把一次决定、旧任务和原始证据准确关联起来。先用固定输入验证，再看是否需要新检索或调度组件。

## 取证边界

按 GitHub 公开 main 三个固定提交抽查源码、试验 PR 与上游说明。未登录个人服务器、读取真实记忆、复跑既有测试或安装候选依赖。文中的“已有”指源码存在，未推断线上启用情况。公开仓与私有部署的差异需在接线前另查。

| 资产 | 能直接利用的部分 | 缺口与下一次检查 |
|---|---|---|
| Mind [e053e33](https://github.com/Lichfa0405/cyrene-mind/blob/e053e330fcfae5580cab304b16649bc54560533d/pyproject.toml) | Python 3.12 以上，基础依赖清单为空。[SourceRef、MemoryRecord](https://github.com/Lichfa0405/cyrene-mind/blob/e053e330fcfae5580cab304b16649bc54560533d/src/cyrene_mind/domain/models.py#L23) 有来源、有效期、替代关系，[EventEnvelope](https://github.com/Lichfa0405/cyrene-mind/blob/e053e330fcfae5580cab304b16649bc54560533d/src/cyrene_mind/domain/models.py#L95) 有发生与记录时间 | 来源含 source_id、content_hash 等。未见专用多根依赖字段。先用实验映射表表达直接父项和最初证据，无须改表 |
| Core 运行管线 | [默认组合](https://github.com/Lichfa0405/cyrene-mind/blob/e053e330fcfae5580cab304b16649bc54560533d/src/cyrene_mind/runtime/composition.py#L58) 使用 legacy_pipeline，[recall](https://github.com/Lichfa0405/cyrene-mind/blob/e053e330fcfae5580cab304b16649bc54560533d/src/cyrene_mind/application/service.py#L326) 可作为召回对照 | [confirm](https://github.com/Lichfa0405/cyrene-mind/blob/e053e330fcfae5580cab304b16649bc54560533d/src/cyrene_mind/application/commitment.py#L293) 在提取开启时拒绝确认。保持承诺路径原配置，禁止为新作业全局切换提取 |
| Memory [acd3869](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/storage.py#L195) | raw_logs、event_stream、L0/L1/L2、auto_facts、关系状态、嵌入和 [tasks](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/storage.py#L244) 已有。按用户与 [任务 ID](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/storage.py#L895) 定位 | 事件与任务建表语句未见共同的稳定项目键。首轮用隔离清单显式绑定，不能用标题猜项目。updated_at 不直接充当强版本号 |
| AstrBot 桥接 | [身份构造](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/remote_memory.py#L138)、[服务入口](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/standalone_app.py#L324)、[prepare 与 record](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/main.py#L423)。插件支持本地处理 | 远程 prepare 异常继续聊天，record 失败记录未确认。该路径未见副本切换、持久补交或冲突对账。须单测请求已执行但回执丢失 |
| EverOS 与 R1 | [实例挂接](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/standalone_app.py#L190)、[上下文合并](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/main.py#L275)、[关键词默认关闭](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/experiments/everos_adapter/adapter.py#L69)、[真实桥接测试入口](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/tests/test_r1_message_interception.py#L1094) | 保留原文放行和自然召回正控。既有小样本不足以证明覆盖全部长期记忆。首轮只读输入可不启动 EverOS |
| Agent-Link [11013ab](https://github.com/Lichfa0405/agent-link/blob/11013abaa0f3dde122c1f226484cff13320f65da/README.md) | [派单](https://github.com/Lichfa0405/agent-link/blob/11013abaa0f3dde122c1f226484cff13320f65da/main.py#L331) 接受指定任务 ID，未提供时生成。已有注册、状态事件、[取消入口](https://github.com/Lichfa0405/agent-link/blob/11013abaa0f3dde122c1f226484cff13320f65da/main.py#L388) | README 明示取消尽力而为、停滞提示有界面语义。接入前验证失联重连、重复编号、接收方去重与结果文件可达性。DSH 对端和 CLI 本次未测 |
| 受监督迭代 | [Mind #7](https://github.com/Lichfa0405/cyrene-mind/pull/7) 的离线恢复演练与 [#8](https://github.com/Lichfa0405/cyrene-mind/pull/8) 的禁返证据评分 | 两份分别取材。#7 材料标明 HOLD，#8 是评分逻辑。均不能证明生产回滚或自动修复可用 |

## 外部组件初筛

链接指向上游仓库或文档。许可栏为本次页面所示范围，最终复用前固定版本、核对目标文件和依赖许可、记录修改与分发条件。尚未跑性能、体积、兼容性或费用基准。

| 对象及上游许可线索 | 价值 | 选择条件与退出办法 |
|---|---|---|
| [AstrBot](https://github.com/AstrBotDevs/AstrBot) · AGPL-3.0 | 既有入口 | 保持适配边界。先验证 QQ 和唯一绑定窗口，再考虑换宿主，避免复制宿主源码进 Core |
| [EverOS](https://github.com/EverMind-AI/EverOS) · Apache-2.0 | 既有经历与资料检索 | 用旧决定与新决定共存的混合库对照。若误召回，停适配器并保留原始来源 |
| [SQLite FTS5](https://www.sqlite.org/fts5.html)、[sqlite-vec](https://github.com/asg017/sqlite-vec) · MIT/Apache-2.0、[lancedb](https://github.com/lancedb/lancedb) · Apache-2.0 | 关键词与向量候选 | 先量中文简称、错别字、同名资料的漏检。sqlite-vec 上游提示尚未到 v1。仅在有增益时多建一份索引，删除后能从来源重建 |
| [dbos-transact-py](https://github.com/dbos-inc/dbos-transact-py) · MIT | 可恢复任务 | [Python 数据库文档](https://docs.dbos.dev/python/tutorials/database-connection/)列出 SQLite 与 Postgres，上游建议生产使用 Postgres。先独立 SQLite 试断点、重复触发、升级后恢复。用同一任务清单与现有方案对照 |
| [litellm](https://github.com/BerriAI/litellm) · [分区许可](https://github.com/BerriAI/litellm/blob/main/LICENSE) | 统一模型路由和成本记录 | 直连难以管理时，先用合成请求验证降级通知、日志脱敏和费用差异。保留直连配置，核对企业目录例外 |
| [changedetection.io](https://github.com/dgtlmoon/changedetection.io) · Apache-2.0 | 跟踪公开网页变化 | 有明确监测需求再试。变化只生成候选事件，验证噪声、重复提醒与取消 |
| [phoenix](https://github.com/Arize-ai/phoenix) · ELv2、[langfuse](https://github.com/langfuse/langfuse) · MIT 有 ee 例外 | 追踪和评估 | 先用脱敏结构化日志。仅在排错成本可量化时二选一，比较保留期、依赖和导出能力 |
| [infisical](https://github.com/Infisical/infisical) · MIT 有 ee 例外 | 凭据管理 | 优先复用已有安全保管能力，跨服务分发成为瓶颈时再评估。需演练撤销和独立恢复 |
| [gvisor](https://github.com/google/gvisor) · Apache-2.0 | 执行隔离 | 后续运行外部代码时与限制挂载的容器比较兼容性和实际资源消耗。MVP 无执行器 |

仓内许可也要按来源核对。[Memory LICENSE](https://github.com/Lichfa0405/cyrene-memory/blob/acd3869f7e6eafdabdf71d8a5d24034c21c16bdd/LICENSE) 标示 MIT。本次在 Mind 和 Agent-Link 选定提交未读到根路径 LICENSE，不能凭此推断其他目录、文件或复制用途的许可状态。

## 选型时如何作决定

每个候选先找一个当前失败样本，固定输入和对照方案。记录安装与维护工时、新增长驻进程、空闲和峰值内存、磁盘增长、响应耗时、错误数、外传字段、回退步骤及能否完整导出。没有可验证收益就保留原方案。

优先顺序为项目绑定与来源追踪 → 离线冲突建议 → 有证据表明漏召回时再引入检索对照 → 明确跨重启需求后实验调度。双库恢复单独演练，不把外部组件数量当成果。
