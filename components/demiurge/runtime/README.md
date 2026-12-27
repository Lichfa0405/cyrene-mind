# R2.4-01 德谬歌独立进程 · 隔离验证

基线 22c6c22。任务范围 allowed_paths 为 components/demiurge/runtime/、components/demiurge/tests/test_runtime_process.py 和组件 README。其余路径只读。仅验证进程生命周期、作业与档案，禁止连接宿主、远端、生产配置、真实材料或自动写回。由独立复核方验收，用户批准合并。

## 本机演练

Linux、Python 3.12，使用仓库根目录。默认无常驻服务，不读环境密钥。下列命令仅创建一次性合成目录。使用本机受信任的个人账户和私有本地文件系统，禁止指定现有 Memory 数据目录或共享挂载。

```bash
state="$(mktemp -d)/demo"
worker=(python3.12 -B -S -m components.demiurge.runtime --state "$state")
"${worker[@]}" init-demo
"${worker[@]}" submit demo-1
"${worker[@]}" status
"${worker[@]}" serve --synthetic-only &
pid=$!
"${worker[@]}" jobs
# 等 jobs 显示 completed 后，替换为实际 job_id 查看档案
# "${worker[@]}" detail JOB_ID
# "${worker[@]}" cancel JOB_ID
kill -TERM "$pid"
wait "$pid"
"${worker[@]}" jobs
```

启动命令输出 started 后调度循环已创建。jobs 支持 --page，从 1 开始，每页 100 条。submit 使用调用者提供的幂等请求号，请只使用合成编号。退出码 0 表示命令成功，作业最终结果另查 detail。退出码 2 表示拒绝、参数错误或不可用。提交结果不明时先查询，再使用相同请求号。运行中取消与已完成可能竞争，以档案为准。服务停机时仍可排队，使用同一目录重新启动即可。用 SIGTERM 或 SIGINT 停止。待审任务需后续显式人工处理，当前 CLI 不开放重派。

## 设计与限制

- 短命令与常驻 worker 复用同一私有 thinker.db 的 JobStore，客户端只备妥请求、查询或取消，不启动调度。无需 TCP、Unix 套接字或额外消息队列。现有手动作业来源在存储中沿用 panel，CLI 外层标注 synthetic-only。并发 1，排队上限 8，关闭计划、反思及外部派发。
- 仅接受固定问题与 event:1。替身检查证据与越界标记后返回固定结论，不能回答任意问题。程序自建最小合成 event_stream，仍依赖现有读取表形状。没有独立配置真实模型、远程记忆接口、服务自动安装、生产鉴权或主机容灾。
- 使用本地文件锁防止同一目录重复启动。status 的 worker_lock_held 只说明采样瞬间锁被持有，不能作为健康证明。提交和取消沿用档案建表检查。status、jobs、detail 以 mode=ro 和 query_only 只读查询，不启动建表事务。目录 0700，文件 0600。校验合成库摘要用于发现意外变化，不能防范同 UID 恶意改写。不要在运行中替换文件或锁。
- 退回时终止该 worker，保留整个独立目录供审计，切回基线即可。未修改既有 thinker 及 Memory，无生产迁移。

## 开发侧复跑，待独立验收

Linux Python 3.12.16，仓库根目录运行 `python -m pytest -q -o addopts= tests components/demiurge/tests` 得 1090 passed。运行 `ruff check components` 通过。仅复验本轮用 `python -m pytest -q -o addopts= components/demiurge/tests/test_runtime_process.py`。

11 项进程测试只复制 runtime 与 thinker，以 -S 启动，不依赖测试环境安装的宿主包。覆盖提交端退出后执行、档案重读、双启动拒绝、8 次并发提交去重、取消、完成后强杀重启、模拟模型在途强杀、权限与材料异常、缺失档案拒绝。强杀在途测试只在被测子进程替换模型并缩短租约至 2 秒，正常进程沿用 15 秒。未验证真实请求终止或付费结果。

## R2.4-01 查询锁竞争跟进（独立增量，待复验）

基线 #17 的 3f7ec1c。范围仅本目录与原进程测试。观察命令原先构建整个 Thinker，Archive 和 JobStore 初始化都会申请 BEGIN IMMEDIATE。独立持有预留写锁时，原版本的三个查询均退出 2，增量均退出 0。新增测试在未提交变更存在时核对上一次已提交状态。detail 在同一读事务中解析作业和关联档案。测试主动关闭 query_only 后建表仍得到 SQLITE_READONLY。写路径、租约、重派规则与原 thinker 未改。

读取视图绑定现有 Archive 和 JobStore 内部查询及格式化方法，升级组件时须同步复核表字段和私有方法。只接受当前合成目录的三张表。读事务仍可能短暂等待或阻塞独占提交，无法保证消除所有 SQLITE_BUSY。status 探测 worker.lock 仍会短暂尝试进程锁。

开发对照使用独立 worker 进程和一个常驻命令调用进程，每 30ms 调用一次 detail。原版 182 次、增量 183 次查询，分别连续完成 20/20 作业，模型替身各调用 20 次，两个库 integrity_check 均为 ok。未重现此前两次 review，无法推断唯一原因。原进程测试与三个新增用例 14 passed。回退时停止隔离 worker，直接切回 3f7ec1c，保留原目录。
