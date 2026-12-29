# EXP-09 · Agent-Link 与 CLI 调度对比矩阵（模拟）

| 场景 | HTTP 替身 | 子进程替身 | 说明 |
| --- | --- | --- | --- |
| startup | 通过 {"ack_state": "succeeded", "final_state": "succeeded", "settle_ms": 0.007, "submit_ms": 0.027} | 通过 {"ack_state": "running", "final_state": "succeeded", "settle_ms": 20.496, "submit_ms": 0.889} | 启动耗时为本机替身实测，不代表真实执行器 |
| output | 通过 {"exit_code": 0, "final_state": "succeeded", "output": "stub-ok", "result_known": true, "settle_ms": 0.004} | 通过 {"exit_code": 0, "final_state": "succeeded", "output": "child-ok", "result_known": true, "settle_ms": 20.511} |  |
| progress | 通过 {"progress_field": "running", "running_observable": true, "state_after_cancel": "cancelled"} | 通过 {"progress_field": "spawned", "running_observable": true, "state_after_cancel": "cancelled"} | 进度只到状态级（RUNNING），无细粒度百分比 |
| lost_contact | 通过 {"ack_state": "unknown", "cancel_detail": "cancel_requested_unconfirmed", "cancel_state": "unknown", "dispatch_retry_allowed": false, "result_known": false, "result_known_after_cancel": false, "state": "unknown"} | 通过 {"ack_state": "unknown", "cancel_detail": "cancel_requested_unconfirmed", "cancel_state": "unknown", "dispatch_retry_allowed": false, "result_known": false, "result_known_after_cancel": false, "state": "unknown"} | 结果未知时禁止自动重派；取消后仍无法确认外部已停 |
| timeout | 通过 {"near_deadline_accepted": true, "near_final_state": "succeeded", "overdue_accepted": false, "overdue_reason": "deadline_already_passed"} | 通过 {"near_deadline_accepted": true, "near_final_state": "succeeded", "overdue_accepted": false, "overdue_reason": "deadline_already_passed"} | 截止时间过期在 submit 时拒绝；替身内未模拟运行中强制超时 |
| cancel | 通过 {"result_known": true, "result_state": "cancelled", "state_after": "cancelled", "state_before": "running"} | 通过 {"result_known": true, "result_state": "cancelled", "state_after": "cancelled", "state_before": "running"} |  |
| duplicate_submit | 通过 {"first_duplicate": false, "first_job_id": "s-dup-1", "second_duplicate": true, "second_job_id": "s-dup-1"} | 通过 {"first_duplicate": false, "first_job_id": "s-dup-1", "second_duplicate": true, "second_job_id": "s-dup-1"} | 同幂等键第二次提交返回同一条记录，不新建 job |
| late_result | 通过 {"result_known_after": true, "state_after": "succeeded", "state_before": "running"} | 通过 {"result_known_after": true, "state_after": "succeeded", "state_before": "running"} | 迟到结果仍可被回收；但结果未知期间不得自动重派 |
