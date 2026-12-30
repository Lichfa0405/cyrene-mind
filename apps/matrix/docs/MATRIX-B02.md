# Matrix B02 · Agent 调度

从侧栏打开「Agent 调度」或访问 `/#dispatch`。这里只展示当前授权项目的执行器和任务状态。原来的「思考任务」读取 Thinker 运行档案，两者数据来源不同。

## 如何看进度

- 进行中包含派发、等待接单、运行及取消确认。B01 已投递但还没有领取时标为「等待领取」。执行者已交付但调度器还没收取时标为「已交付」。
- 等待中包含排队、等待依赖及暂停。待审核只统计 awaiting_review。回执表示当前尝试有已接受的结果记录，人工审核仍在调度端进行。
- 需处理包含待决定、失败、返工及不识别的状态。结果未知时先核对原尝试和外部记录，不能以此认定执行失败或直接重派。
- 已结束包含完成和取消。点分组筛选，点「全部」复原。各组计数覆盖整个授权范围，列表每组最多显示最近更新的 40 项。右上角刷新会保留筛选，切页清空数据。
- 执行器显示接入类型、配置的并发上限和最近心跳。按 B00 默认 120 秒判定过期，时间超前超过 5 秒也视为过期。在线状态不保证当前有可用额度或空闲进程。短编号仅在本次服务运行期内用于对照，不能用来授权操作。

## 只读边界

默认没有配置，不创建库，不影响总览。经管理员核准后，在 Matrix 专用配置快照中把下列合成示例替换为明确映射。配置变化需重启 Matrix。不要从 Memory 的默认主体或项目名推测绑定。

```json
{
  "owner_user_id": "demo-owner",
  "matrix_dispatch": {
    "owner_user_id": "demo-owner",
    "subject_id": "demo",
    "project_id": "sample"
  }
}
```

只从数据目录内固定的 `agent_dispatch.db` 读取 schema 1。使用只读连接、query_only 和一次读取事务。支持 B00，B01 有 pull_jobs 时额外关联当前尝试和作业编号。无需在 Matrix 进程中安装或启动调度器。使用专用受控目录，优先用单独的合成库或经授权的一致性快照。禁止把 Matrix 指向可写调度库或生产记忆库。

`GET /matrix/api/dispatch/activity` 沿用登录鉴权，拒绝查询参数，响应不缓存。未配置返回 not_configured，配置错误、库缺失或不兼容返回 503，撤权响应 401/403。按主体和项目精确过滤，执行器另需项目授权。单主体最多检查 1024 个执行器，授权项目最多展示 128 个，超限明确报不可用。接口不读取标题、任务描述、结果正文、审核意见、原始凭证或领取摘要。无派发、取消、确认、重试、审核写入口。

## 独立复验

在仓库根目录执行。浏览器脚本仅建立临时合成库，使用 Playwright 和已安装的 Chromium，可通过 MATRIX_CHROMIUM 指定浏览器。设置 MATRIX_SCREENSHOTS 指向空目录可保存桌面和移动端浅深色截图。

```bash
python3 -m unittest discover -s apps/matrix/tests
node apps/matrix/tests/dispatch_smoke.cjs
node apps/matrix/tests/dispatch_browser.cjs
```

如需交叉验证，将 PYTHONPATH 指到单独检出的 B01 的 components 目录，执行下列脚本。它创建临时调度库并调用 Python 编译检查，验证排队、等待领取、已交付、待审核和完成，不调用在线模型。

```bash
python3 apps/matrix/tests/dispatch_integration.py
```

撤回时移除 Matrix 专用配置中的 matrix_dispatch 并重启 Matrix，不删除调度库，不改变任务和执行器状态。
