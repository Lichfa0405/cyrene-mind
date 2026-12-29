# Matrix 03C · 思考任务

在侧栏选择「思考任务」或登录后访问 `/#thinker`。模块矩阵的德谬歌卡片也通往这里。原有「德谬歌评测」保留在 `/#star`，评测样例不计入任务列表。

## 怎样看进度

- 计数覆盖当前主体的全部调度任务。列表展示最多 50 条，先展示运行中和取消中的任务，再按优先级和提交时间显示排队任务，其余按创建时间倒序显示。筛选仅作用于这 50 条。已归档但未进入调度队列的独立运行不计入任务数。
- 展开一条任务，查看提交、开始和结束时间，以及最近 5 次执行尝试。时间按浏览器时区显示。短编号用于区分列表项，不能据此请求宿主详情。
- 「证据不足」表示宿主未取得充分依据。「待复核」可能表示请求已经发出但结果未确认。此时请先核对宿主，避免重复提交。执行尝试与运行档案分别展示，允许一边处于待复核、另一边已中断。
- 右上角可手动刷新。页面可见时随总览约每 60 秒刷新，保留筛选和展开项。这里显示最近一次读取的状态，不依据经过时间估算百分比，也不推断任务是否卡死。
- 「暂无调度任务」表示查询成功且记录为空。缺库、宿主表结构不兼容、主体配置变化或读取失败会显示不可用，清空旧列表。不会回退到合成记录。

## 数据范围

`GET /matrix/api/thinker/activity` 需要 Matrix 认证，不接受查询参数。响应包含生成时间、演示标志、状态计数、任务与执行尝试的元数据。沿用只读 SQLite 连接，精确匹配配置中的 owner。执行尝试通过已授权任务的键读取，关联档案需再次匹配 owner。

所有具备 Matrix 访问权限的登录者均能查看该主体的调度元数据。此页不依赖记忆正文或聊天开关。不会读取问题、提示词、模型输出、凭据或档案详情，也不提供提交、重试、取消、审批及写回操作。

## 隔离演示

在仓库根目录使用 Python 3.11+，选择空闲端口。以下示例使用全新临时目录、独立令牌和回环地址，清空继承的服务配置。演示包含 9 个合成任务，不会启动模型或调度器。

```sh
work=$(mktemp -d)
python3 apps/matrix/docs/make_memory_demo.py "$work/demo" --thinker
env -i PATH="$PATH" HOME="$work" python3 apps/matrix/backend/server.py \
  --host 127.0.0.1 --port 8766 --db-dir "$work/demo/data" \
  --prod-config "$work/demo/demo.json" --token-file "$work/token"
```

仅在本机读取临时令牌并登录，访问 `http://127.0.0.1:8766/#thinker`。不要把令牌放进链接或截图。退出时按 Ctrl+C 并清理本次临时目录。省略 `--thinker` 在另一全新目录生成空队列。不要对现有部署运行演示生成器。

### 复验

```sh
python3 -B -m unittest discover -s apps/matrix/tests
node apps/matrix/tests/smoke.cjs
node apps/matrix/tests/chat_smoke.cjs
node apps/matrix/tests/theme_smoke.cjs
node apps/matrix/tests/thinker_smoke.cjs
```

浏览器复查时覆盖桌面与移动端、深浅色、筛选和刷新、待复核与档案中断并存、多次尝试、空库、断连、撤权以及切页后迟到的响应。

## Fix01 复查

「需关注」下可按具体状态再筛选。短编号仅用于区分任务。已结束的记录显示开始到结束的时长，执行中的记录显示开始到快照采集时的时长。精度为秒，时间缺失或顺序异常时不估算。任务时间与各次尝试的时长分别计算。

在具备 Playwright 和 Chromium 的 Linux 环境，从仓库根目录运行以下命令。脚本自行创建并清理隔离实例，无需提供生产配置。若用系统浏览器，可另行设置 MATRIX_CHROMIUM 为可执行文件路径。

```sh
MATRIX_SCREENSHOTS="$(mktemp -d)"
export MATRIX_SCREENSHOTS
node apps/matrix/tests/thinker_browser.cjs
```

脚本通过主题面板切换浅色和深色，在桌面与移动端分别检查实际模式、卡片和页面背景色以及横向溢出。断言通过后才保存对应列表和展开态截图。请保留运行日志与这次生成的 8 张截图。
