# S2-05 · 集成验收与回滚验证

状态：blocked
基准 Commit：`720fbcb`

## 目标
把前四个任务的产出串起来验一遍：能不能装、能不能跑、出错时能不能退。产出 Stage 2 的验收报告。

## 非目标
不新增功能；不改公共接口；不碰生产环境。

## 前置依赖
S2-02 ～ S2-04 完成。

## 输入资料
· 前四项任务的交付说明
· `docs/stages/stage-2/STAGE2_PLAN.md` 的 DoD 五条

## allowed_paths（只可改这些）
· `tests/test_integration.py`（新建）
· `docs/STAGE2_ACCEPTANCE.md`（新建）
· `README.md`（补验收命令）

## protected_paths（禁止修改）
· `src/cyrene_mind/**` 业务代码（发现问题只记录，不擅自改）
· 运行中的插件目录

## 实现要求
1 端到端：构造消息 → record → recall → get_profile，全用 Fake，断言三条路径贯通。
2 边界：空查询、超长内容、重复 idempotency_key、时间非 UTC、confidence 越界。
3 回滚验证：按 `tools/f04_rollback_drill.sh` 的思路说明「Core 出问题怎么退回旧插件」，写清命令与预期。
4 逐条核对 DoD 五条，给出「通过 / 不通过 + 证据」。

## 验收标准
· `pytest -q` 全仓库全绿
· DoD 五条每条都有可复现命令或日志证据
· 验收报告含「已知不足」一节，如实列出未覆盖项

## 交付格式
提交哈希、验收报告路径、DoD 逐条结论、未覆盖项清单。

## 风险与回滚
若某条 DoD 未达成：不改 DoD 去迁就实现，标为未通过并说明阻塞点。
