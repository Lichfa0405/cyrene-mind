# R2.4 只读管理视图 · 离线契约提案 v1

开发候选，待昔涟独立复核和用户批准。基线为 #20 afd47dcf7830977df936421d82ebc57663d62800，已包含 #17。只新增本目录和同组件 tests/test_management.py。未接入现有命令、HTTP、面板、桥接、生产配置或 Core。管理台设计仍留给 EXP-08。

## 调用边界

仅限 Linux 单用户可信宿主。宿主先用 runtime 的 init-demo 建立一次性合成目录，自己决定是否显式打开视图。调用方只传普通字典。主体来自 Reader 固定的 offline-demo，来源固定为本地合成演练。不得向不受信任的代码交出 Python 对象。调用追踪由宿主负责，视图不保存请求或返回原始请求号。跨进程身份、授权、撤销及审计仍需单独设计和批准。

```python
from components.demiurge.management import OfflineView

# root 为宿主持有的合成目录绝对 Path
closed = OfflineView(root)
assert closed.query({"op": "status"}) == {"v": 1, "error": "policy_denied"}
view = OfflineView(root, enabled=True)
page = view.query({"op": "jobs", "page": 1})
if page.get("data", {}).get("jobs"):
    key = page["data"]["jobs"][0]["job_id"]
    result = view.query({"op": "detail", "job_id": key})
```

仅字面布尔 True 打开。关停时宿主停止转发，丢弃全部视图引用。绑定失败须重新检查后显式构造。每次请求复核私有目录、合成标记和档案，沿用 Reader 绑定的文件身份、表检查、mode=ro 和 query_only。仅支持回滚日志格式，拒绝 WAL 以避免创建辅助文件。只读查询不会创建档案、探测 worker 锁、领取作业或恢复队列。

Fix04：Linux SQLite 的 POSIX 进程锁可能因同进程原始文件描述符关闭而释放，因此合成标记/源库摘要及档案版本字节由每次限时独立子进程读取。子进程只读打开固定路径、校验文件身份与安全属性、不访问 SQLite、不输出内容；父进程前后校验源库与档案身份，并令 Reader 绑定同一档案 inode。实际 SQL 仍通过 SQLite 自身 mode=ro/query_only 读取提交状态。子进程异常、超时、拒绝时 fail closed，不自动重试。只读检查不支持不受信任的目录替换或并行 journal_mode 迁移；正式宿主须先通过单独验收。新增短命子进程有延迟成本，管理视图仍仅离线、低频、显式打开。

## 请求和返回

返回为 {"v":1,"data":…} 或 {"v":1,"error":固定错误码}。禁止额外字段。三个操作都无法传入主体、路径或操作权限。

| op | 其他入参 | data |
|---|---|---|
| status | 无 | counts 按任务状态计数，零项省略。不能推断进程健康 |
| jobs | page 可省略，整数 1 至 1000000，默认 1 | page 与 jobs 数组。沿用 Reader 顺序，每页最多 100 条，只有 job_id、status、attempt_no |
| detail | job_id 为 32 位小写十六进制字符串 | 同一任务摘要及 model_calls、citation_count。尚无记录时两项为 null。模型调用次数未知时为 null |

状态限 queued、running、cancelling、cancelled、completed、insufficient、failed、timed_out、interrupted、review。任务编号用于关联，不能作为凭证。摘要不含结果文本、原文、引用编号、推理、用量明细、请求号、执行号、错误内容或路径。详情在一次读事务取得记录，检查最近尝试与执行号、最终引用顺序与来源。已结算任务核对当前尝试与执行记录。review 对应 interrupted 执行记录。运行中允许执行记录先结束，取消后保留已结束的失败记录或此前待复核、中断的尝试。排队或取消后无当前运行号时，首次领取前或人工确认重试后计数为空。此时若已有尝试，最近一次须与任务尝试编号一致且处于 review 或 interrupted，否则详情返回 unavailable。存在运行号但缺少对应记录时返回 unavailable。计数不证明内容正确，旧记录的 final_refs 可能由 Archive 从来源重建。

关闭返回 policy_denied，非法请求返回 validation，未知或其他主体编号统一返回 not_found。不可读、身份变化、结构异常或检测出的关联冲突返回 unavailable，不回显异常。各请求独立采样，分页之间记录可移动。依赖可信目录、当前内部 Reader 和三表合成档案。不能防范同用户恶意篡改、文件检查与打开间竞争或原地重写。没有完整数据库审计或生产鉴权。

## 开发复跑

Linux Python 3.12.16，在仓库根目录使用已安装的开发工具。只需公开仓库测试依赖，未新增项目依赖。

```bash
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
python -B -m pytest -q -o addopts= components/demiurge/tests/test_management.py
python -B -m pytest -q -o addopts= tests components/demiurge/tests
ruff check components
```

专项 43 passed，基于 #20 的候选全量 1136 passed，组件静态检查通过。先用两条同主体任务人为错接执行号，初版错误返回统计，增加最近尝试核对后用例通过。此防线只在新视图，原 CLI 未改。回退时停止使用视图，切回 #20 即可，无数据迁移。合并顺序由用户决定，如 #20 已合入，须重新核对增量。

[独立验收任务单](ACCEPTANCE.md)
