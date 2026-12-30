# Matrix B03 · 任务管理

B02 的「Agent 调度」继续提供只读统计。B03 另外提供「管理任务」弹窗，只有完成下方配置后才出现。首次试用请用临时库和合成执行器。未授权上线或开放公网。

## 使用流程

1. 新建任务，选择文本评审或 Python 语法检查，按短编号指定一个执行器。核对内容和接收方后确认。任务进入队列，调度和领取仍由独立服务处理。当前页面没有执行命令、启动模型、强制重派或修改额度的接口。
2. 排队或返工中的任务可以暂停。暂停状态支持改派、追加文本要求、恢复排队或取消。Python 语法检查只编译任务描述，修改源码时请取消旧任务后重建。
3. 已经领取的任务取消后先显示等待停止确认。执行器须检查取消请求并确认停止，再由调度器 poll 结算。失联、超时和未知结果必须核对原尝试。
4. 在待审核任务里检查提交内容、补充要求、尝试次数、结果摘要和测试退出码。结果由外部执行器提供，页面仅以纯文本呈现。审核通过结束任务，退回必须填写原因。文本评审返工会将原因带入下一轮要求，默认三次尝试后转人工处理。
5. 操作完成后关闭弹窗，调度快照刷新。若提示未确认，先重新打开列表核对，避免重复创建。短编号不具有授权作用。

只显示和操作本项目经 B03 创建、带专门审计记录且没有父子或依赖关系的任务。普通 CLI 任务和其他来源的任务只进入 B02 聚合。列表待审核优先，每页 100 条。列表不读取结果正文，打开详情才请求该次交付。所有登录该管理实例的用户共享同一所有者权限，不适合多用户系统。不要将管理实例的访问令牌与只读用户共享。

## 双分支验收

Matrix 基于 B02，管理端依赖配套的 agent_dispatch.management。可分别检出两个分支。将下列路径替换为绝对路径，如已在同一仓库整合则指向当前仓库的 components。只启用 B02 时不需要该组件。

```bash
export MATRIX_B03_COMPONENTS=/path/to/dispatch-checkout/components
export PYTHONPATH="$MATRIX_B03_COMPONENTS"
python3 -c 'from agent_dispatch.management import ProjectDesk'
python3 -m unittest discover -s apps/matrix/tests
node apps/matrix/tests/orders_smoke.cjs
node apps/matrix/tests/orders_browser.cjs
```

缺组件时独立控制测试会跳过依赖部分，不能算管理验收通过。orders_smoke 使用模拟 DOM，实际启动本机 Matrix 临时服务并通过 Cookie、JSON、SQLite 走通业务。orders_browser 需要 Playwright 与 Chromium，支持 MATRIX_CHROMIUM 和 MATRIX_SCREENSHOTS。两个脚本只创建合成数据，不接入外部账号。浏览器需同时检查 1440 和 390 像素、浅深色、Esc 关闭和无横向溢出。

## 手动隔离演示

在仓库根目录配置好上述 PYTHONPATH。使用全新临时目录，不得复用正式的令牌文件、Memory 数据目录或调度库。

```bash
umask 077
base=$(mktemp -d)
python3 apps/matrix/docs/make_orders_demo.py "$base/demo"
MATRIX_COOKIE_SECURE=1 MATRIX_DISPATCH_CONTROL_DIR="$base/demo/work-orders" \
  python3 apps/matrix/backend/server.py --host 127.0.0.1 --port 0 \
    --db-dir "$base/demo/data" --prod-config "$base/demo/demo.json" --token-file "$base/token"
```

仅在隔离本机查看。示例库含两个已提交结果的合成任务和两个登记的执行器。没有后台派发进程。新建任务保持排队符合预期。结束后停掉演示进程，清理本次临时目录。撤销哨兵测试使用独立目录，避免复用旧状态。

## 启用与撤回

- 需要可信 HTTPS 入口、显式 Secure Cookie 和 IPv4 回环监听。HTTP 局域网过渡实例不能启用。宿主配置快照沿用 B02 的 matrix_dispatch 显式映射并另设布尔值 matrix_order_management 为 true。环境变量 MATRIX_DISPATCH_CONTROL_DIR 必须是专用调度目录绝对路径，与 Memory 数据目录互不包含。目录内必须已有 agent_dispatch.db，由服务方初始化。管理实例的 B02 快照也切到这一份库。
- 管理进程需要该独立目录的写权限，Memory 仍应只有只读权限。使用隔离账号和受控目录，保证无其他非受信任写入方。不得放宽生产 Memory、WAL、SHM 权限来启用此功能。
- 管理请求固定为 POST /matrix/api/dispatch/desk，禁止查询参数。要求同源、专用请求头、JSON 和有效 Cookie，会话与票据绑定。管理接口不接受 Bearer。服务端只在内存保存引用，最多 2048 个，10 分钟过期。提交前重查会话、配置、数据库文件身份和任务版本。切页关闭弹窗、取消客户端等待，不撤销已经提交的操作。
- 对配置撤销、数据库替换或失效采取拒绝策略，恢复后需重启管理实例。紧急时启用现有撤销哨兵，按既有流程轮换令牌。退出登录不会取消已领取的任务。
- 撤回时关闭管理实例，移除环境开关和配置开关，重启为原只读服务。保留调度数据库和审计记录，不恢复历史令牌，不自动重发任何任务。若仍需 B02，只读目录按原有方案另行配置。
