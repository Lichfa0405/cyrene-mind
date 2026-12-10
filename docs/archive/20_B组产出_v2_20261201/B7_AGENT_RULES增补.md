# B7 基于真实 AGENT_RULES 的增补

源文件：`/workspace/repo/AGENT_RULES.md`。

以下为建议追加至第 5 节交付格式之后、第 6 节之前。

## 9. 本轮审查与修复责任矩阵

| 角色 | 职责 | 禁止行为 | 本轮验收责任人 |
|---|---|---|---|
| Architect/Owner | 架构决定、数据迁移批准、合并批准、最终验收 | — | 用户 |
| Coordinator | 汇集证据、拆任务、校验依赖与交付完整性 | 不直接拥有生产权限，不替代人工验收 | 用户指定；未指定时不标完成 |
| Implementer | 只修改任务书允许路径；提交 diff、测试和回滚说明 | 不碰生产库、配置、密钥、真实用户数据 | 实施 Agent |
| Reviewer | 仅读 diff/源码审查；复核测试证据 | 不充当唯一验收者，不同时代行实现 | 独立 Review Agent 或用户 |
| Contract Owner | 审核公共 DTO/Port/Schema 变更 | 未同步后续实现不得合并接口提案 | 用户指定的 Contract Owner |

## 10. 本轮任务边界

- `allowed_paths` 默认仅为指定插件目录和 `out2`；本轮不得改运行目录。
- `protected_paths` 包括：
  - `cyrene_memory.db`
  - AstrBot 运行目录
  - 真实归档目录
  - 配置文件、密钥、用户聊天数据
- 本轮交付物只允许 diff、patch、设计和测试补丁，不得落生产迁移。
- 公共接口、数据库 Schema、数据迁移三类变更必须有 Contract Owner 和 Architect/Owner 批准。
- Reviewer 的结论只计入证据，不计入最终验收。

## 11. 验收责任人

每项交付必须有一名明确验收人：

| 验收项 | 实施责任人 | 独立复核人 | 最终批准人 |
|---|---|---|---|
| recall/data_reader 参数与迁移 | Implementer | Reviewer | Architect/Owner |
| 页面 API 与数据隔离 | Implementer | Reviewer | Architect/Owner |
| 归档 candidate/幂等设计 | Contract Owner 草案、Implementer 实施后复核 | Reviewer | Architect/Owner |
| 反思 batch 状态机 | Implementer；不得绕过 Storage | Reviewer | Architect/Owner |
| 数据库备份/恢复/迁移 | 实施前由 Coordinator 组织 | Reviewer 核对脚本 | Architect/Owner 单独批准 |
| 真实生产验证 | 不得由 AI Agent 自主执行 | Reviewer 或用户现场复核 | Architect/Owner |

## 12. 任务完成门槛

引用真实规则：

- “没有测试结果不得标记完成；不能运行测试时必须说明原因，不得伪称通过。”（AGENT_RULES.md 第 5 节）
- “Agent 生成的代码、事实、记忆和设计均为候选产物，必须经过测试和人工验收。”（第 2 节）
- “一个 Agent 改接口、另一个 Agent 未同步实现”禁止并行。（第 7 节）
- “所有迁移必须幂等、可 dry-run、可备份、可回滚。”（第 6 节）

因此，本次只能交付“待实施/待验收”状态；不得写“已修复已验收”。

## 13. 本轮验证最小证据包

- 基线 commit 与工作区状态；
- 修改文件清单；
- 单测或脚本完整结果；
- 双用户隔离断言；
- 归档幂等和断点恢复断言；
- 反思 batch 重放断言；
- 回滚步骤和数据库备份校验；
- 最终人工验收签名或明确批准。
