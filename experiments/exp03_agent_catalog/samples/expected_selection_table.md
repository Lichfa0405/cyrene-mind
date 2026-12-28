# EXP-03 执行器选择表（仅建议，不派单）

- 任务：`task-synth-042` · 项目：`proj-synth-atlas` · 评估时间：`2026-04-10T08:00:00Z`
- 人工加急：已请求（`synth-operator`）；越过授权/硬过滤：否
- 结论：建议候选 `ex-agg-orbit-vision`（仅建议，不派单；dispatch_executed=false）

## 候选排序

| 排名 | 执行器 | 平台（类型） | 模型 | 额度到期（UTC） | 预估成本 | 历史成功率 | 剩余并发/上限 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | ex-agg-orbit-vision | agg-orbit（aggregator） | synth-vision-1 | 2026-04-10T08:40:00Z | CNY 2.4 | 0.93 | 2/4 |
| 2 | ex-direct-nova-vision | direct-nova（direct） | synth-vision-1 | 2026-04-12T00:00:00Z | CNY 1.6 | 0.97 | 2/2 |

## 淘汰清单

| 执行器 | 平台（类型） | 模型 | 淘汰原因 |
| --- | --- | --- | --- |
| ex-agg-orbit-text | agg-orbit（aggregator） | synth-text-1 | missing_model_capabilities（missing=image_understanding） |
| ex-all-busy | agg-iron（aggregator） | synth-vision-3 | concurrency_full（remaining=0, needed=1, limit=2, in_use=2） |
| ex-auth-revoked | agg-velvet（aggregator） | synth-vision-1 | authorization_revoked（status=revoked, revoked_at=2026-04-09T12:00:00Z） |
| ex-cost-other-currency | agg-global（aggregator） | synth-vision-2 | cost_currency_mismatch（executor_currency=USD, task_currency=CNY） |
| ex-data-level-insufficient | agg-public（aggregator） | synth-vision-2 | data_level_insufficient（required=internal, max_supported=public） |
| ex-deadline-missed | agg-slow（aggregator） | synth-vision-2 | deadline_missed（earliest_start_at=2026-04-10T08:55:00Z, expected_finish_at=2026-04-10T09:05:00Z, deadline=2026-04-10T09:00:00Z） |
| ex-direct-basic-vision | direct-basic（direct） | synth-vision-1 | missing_tool_capabilities（missing=code_execution） |
| ex-free-hobby-vision | free-hobby（aggregator） | synth-hobby-1 | missing_model_capabilities（missing=image_understanding） |
| ex-health-down | direct-nova（direct） | synth-vision-2 | health_unhealthy（status=down） |
| ex-health-stale | agg-static（aggregator） | synth-vision-2 | health_status_stale（checked_at=2026-04-10T07:30:00Z, age_seconds=1800, max_age_seconds=900） |
| ex-license-not-allowed | agg-ivory（aggregator） | synth-vision-2 | license_not_allowed（license_id=lic-synth-borealis-only, project_id=proj-synth-atlas） |
| ex-quota-expiring-too-soon | agg-ember（aggregator） | synth-vision-2 | quota_expires_before_completion（expires_at=2026-04-10T08:05:00Z, expected_finish_at=2026-04-10T08:10:00Z） |
| ex-quota-stale | agg-frozen（aggregator） | synth-vision-2 | quota_status_stale（checked_at=2026-04-10T06:00:00Z, age_seconds=7200, max_age_seconds=3600） |
| ex-quota-unknown | agg-mist（aggregator） | synth-vision-2 | quota_balance_unknown（kind=credits） |

统计：共 16 个执行器，可选 2，淘汰 14。
