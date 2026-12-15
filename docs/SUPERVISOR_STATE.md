# 离线监督账本：同一版任务只领一次

`eval/supervisor_state.py` 是一个独立的 Python 3.12 标准库工具，不接 Core、宿主、网络、密钥、真实数据或工作队列。它记载领单与结果，**不会自动调用执行器、写入项目、批准上线或做试部署**。只在可信本地目录创建新的临时 SQLite 文件，不能指向任何现有业务数据库。

## 可复跑的最小例子

在仓库根目录运行。示例仅用合成数据，实际产生一次领单和一份失败回执，不启动任何执行器。换进程继续时能看到待复核证据，但不能再领取。请勿把本地账本提交到仓库。

```bash
work=$(mktemp -d)
db="$work/supervisor.sqlite"
python -B - "$db" <<'PY'
import sys
from eval.supervisor_state import SupervisorStore, digest

s = SupervisorStore(sys.argv[1])
key = ("fixture-one", 1)
identity = {"task_id": key[0], "version": key[1]}
task = {
    **identity, "defect": "旧答案与新答案同时出现却被判为正确",
    "base_sha": "a" * 40, "allowed_files": ["fixture.txt"],
    "limits": ["仅合成输入", "不调用外部模型"],
    "stop_conditions": ["范围变化", "检查失败"],
}
s.register(task)
s.authorize(*key, {
    **identity, "ticket_sha256": digest(task), "actor": "fixture-dispatcher",
    "executor_id": "fixture-worker", "allow_dispatch": True,
})
claim = s.claim(*key, "fixture-worker")
assert claim is not None
s.record_receipt(*key, {
    **claim, "status": "failed", "base_sha": task["base_sha"], "head_sha": None,
    "changed_files": [], "patch_sha256": None, "log_sha256": None,
    "checks": [], "limits": ["合成失败样例，无候选提交"],
})
PY
python -B -m eval.supervisor_state --db "$db" pending
echo '{"task_id":"fixture-one","version":1,"executor_id":"fixture-worker"}' |
  python -B -m eval.supervisor_state --db "$db" claim  # null
python -B - "$db" <<'PY'
import sys
from eval.supervisor_state import SupervisorStore, digest

s = SupervisorStore(sys.argv[1])
record, = s.pending()
receipt = record["receipt"]
assert receipt["status"] == "failed" and receipt["head_sha"] is None
review = {
    "task_id": receipt["task_id"], "version": receipt["version"],
    "reviewer_id": "fixture-reviewer", "receipt_sha256": digest(receipt),
    "decision": "no_go", "evidence_sha256": digest({"missing_candidate": True}),
    "reasons": ["合成检查：没有候选提交可供复测"],
}
assert s.record_review("fixture-one", 1, review)["stage"] == "no_go"
assert s.pending() == []
PY
echo '{"task_id":"fixture-one","version":1}' |
  python -B -m eval.supervisor_state --db "$db" show
```

## 每一步能做什么

| 动作 | 标准输入（一个 JSON 对象） | 结果 |
|---|---|---|
| `register` | 上例的 task：缺陷、版本、完整基线、相对文件白名单、限制和停止条件 | `awaiting_authorization` |
| `authorize` | 显式 `allow_dispatch: true`、任务摘要、发单者、执行者；可加整型 UTC 秒 `expires_at` | `authorized`；授权只管领单 |
| `claim` | task_id、version、executor_id | 首次返回新 claim 对象，再次返回 JSON `null`；不是授权时拒绝 |
| `reconcile` | 无 | 所有 `claimed` 且无回执的任务，人工核对，不会重排 |
| `receipt` | 原 claim 全部字段，加状态、基线、候选、已排序文件、补丁/日志摘要、检查和限制 | `evaluation_pending`，包含失败、超时或取消 |
| `pending` | 无 | 尚无独立评测的完整快照列表 |
| `review` | 身份、独立评测者、回执摘要、独立证据摘要、结论和原因 | `no_go`、`hold` 或 `approval_pending`，**都不是批准** |
| `gate` | 仅 `fixture-` 测试任务的合成决定，见 [模拟审核](SUPERVISOR_GATE.md) | `fixture_refused` 或 `fixture_approved`，仅历史记录，不触发后续动作 |
| `import-manual` | `{"task":…,"authorization":…,"receipt":…}`，回执的 claim_id 以 `manual-` 开头 | 原子存档一份事后回执；`origin=manual`、`claim=null`、`claim_success=false`，始终不能领单或进入试验 |
| `show` | task_id、version | 当前快照，缺项为 null |

命令格式：`python -B -m eval.supervisor_state --db PATH ACTION`。成功退出 0，输入或账本错误退出 1（标准输出为空），参数错误退出 2。输入上限 512 KiB，重复键拒绝。相同内容重放返回当前状态，冲突副本、乱序写入、版本不符均拒绝。只有 `claim` 的首次非空返回代表一次新领单；不能从 `show`、重放、存档字段或缺失授权中重新构造领单。

- 标识：task_id、actor、executor_id、reviewer_id 使用 1–128 个 ASCII 字母、数字或 `_.:-`，首位为字母或数字；版本是正整数。文件名仅用 ASCII 字母、数字、`._-/`，拒绝绝对路径、通配符和空/父级/仓库元数据路径段。这是证据范围约束，**不是文件系统沙箱**。任务里的自然语言限制和停止条件由监督者执行，只有结构化的授权过期时间在领单时比较。
- 绑定：任务、回执等 JSON 用排序键、UTF-8、紧凑分隔符、禁止 NaN 的 SHA-256（`digest`）。Git ID 为完整 40 位小写十六进制。回执的 status 为 `succeeded`、`failed`、`timeout` 或 `cancelled`；失败类允许缺失候选、补丁或日志时显式填 null。checks 为 `[{"name":"unit","exit_code":0}]` 形式，退出码是整数，不能用布尔值。
- 复核：先按归档的回执复现、核对外部证据原件，再把不可变原件摘要写入 `evidence_sha256`；原件应与对应测试包单独留存，摘要不能替代测试。执行者不得自评。状态失败、有失败检查、检查为空、无提交变化或超范围，均不可进入待批准。即使全绿，也只能等独立复核。只有合成身份、SQLite 领单、独立审核人、未过期且完全匹配的模拟门才可记入模拟决定。历史决定不会延长期限，实际使用时仍须重新校验。
- 宕机：以 `(task_id,version)` 为键，在 `BEGIN IMMEDIATE` 事务里判定并追加唯一领单，同库多进程竞争只有一个胜者。拿到领单后若程序退出或执行器可能已提交但结果未知，不能推断未执行。按原 claim_id 向原执行方人工核对，再登记一次真实回执；无法查明就保留 `claimed`。没有租期重发，也不保证外部调用恰好执行一次。真实的再次尝试需要新任务版本和新授权。回执已提交而复核未提交时，用 `pending` 恢复，无需也不得重跑执行器。
- 信任和回滚：只信任受控目录、签发者和独立核验过的原件。SQLite 追加、UTC 入账时间和串联摘要用来发现误改，不是签名，也不能抵御有权重写整个文件、删掉尾部记录或回滚快照的操作者。不要复制或还原旧账本来重发。撤回实验代码不涉及任何生产迁移；保留原账本供核对。

测试：集成模拟门模块后，运行 `python -m pytest -o addopts='' -q tests/test_supervisor_state.py`。覆盖真实 CLI 新进程、六路竞争、未知结果、恢复复核、版本和权限、失败/超时/取消、冲突重放、手动归档、模拟拒绝与批准、证据误改和非专用数据库拒绝。
