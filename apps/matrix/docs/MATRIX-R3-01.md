# Matrix R3-01 · 反思中心

从总览的「反思与归档」或侧栏进入 `/#reflect`。新页专门看自动反思，旧版批次仍留在总览。点击右上角刷新会保留审核状态和风险筛选，离开页面清空本次快照。

## 如何判断进度

- 「待审核与暂挂」只合计 pending 和 hold，延后单列。「其中高风险」只计算这两组的 high 项。下方「仅看高风险」与所选审核状态取交集。
- 「已接受待跟进」是人工审核结果，不代表正式写回。每组统计的是候选条数，一批可能有多条候选。
- 控制状态取自持久账本，不能证明进程存活。单批试点的调度控制始终停止，需结合最近批次查看派发和结算。派发标记不能证明模型给出了有效回答。结果未知、暂挂或长时间未结算应由宿主核查，不要自动重派。
- 全部自动反思表缺失或当前主体没有控制记录时显示尚未初始化。部分缺表、版本不兼容、主体配置变更或主库不可读时清空并提示不可用。不把旧版批次计入候选。

## 接口与保护

新增登录后只读的 `GET /matrix/api/reflection/activity`。拒绝查询参数，查询前后复查主体和认证代次。以单个只读 SQLite 事务统计授权主体的控制、成功与失败时间、分类计数、批次总数及最近 30 批。只接受已知枚举和数值时间，不输出原始编号、来源、建议、正文、理由、审核人或备注。不增加审核按钮及写接口，不修改 Memory 库或现有控制状态。Matrix 不需要持有模型密钥或 Memory 页面令牌。

## 隔离复验

在 apps/matrix 下运行。浏览器脚本使用临时目录和回环服务，需安装 Playwright 及 Chromium，可用 MATRIX_CHROMIUM 指定浏览器可执行文件。

```sh
python3 -m unittest discover -s tests
for file in tests/*smoke.cjs; do node "$file" || exit 1; done
node tests/reflection_browser.cjs
```

可用 `python3 docs/make_memory_demo.py ./reflection-demo --reflection` 创建全新合成演示目录，包含 5 个批次、11 条候选。演示页有明确标记。生产展示依赖 Memory 的 schema v1；无需启用记忆正文或聊天。回退仅恢复上一版 Matrix 代码，不改 Memory 及其账本。
