# Cyrene Matrix

独立的只读项目总览。直接在浏览器打开 frontend/index.html 或在仓库根目录执行以下命令。

```sh
python -m http.server 8765 --bind 127.0.0.1 --directory apps/matrix/frontend
```

访问 http://127.0.0.1:8765/ ，用 Ctrl+C 停止。无需安装 AstrBot、运行数据库、配置模型或构建前端。

- 通过侧栏查看里程碑、模块、记忆来源、复验与整改清单。按 / 搜索，Esc 关闭详情。
- frontend/snapshot.js 为合成示例，阶段说明和整改方向为静态演示，非线上监控。只在本地受信副本中替换汇总对象。请勿提交私人数据、原始档案、密钥或题目。
- memory 顺序为 event、L0、L1、L2、task、relationship。metrics 为自主追加、追加成功、宽松结论、目标引用、宽松最终及严格最终的题数，分母为 positive。multi 为多证据通过数和总数。first 顺序为 completed、failed、insufficient、interrupted。retry 单列重试完成数。
- 本页只展示汇总，不从生产服务取数。外部链接仅在点击后访问 GitHub。

## 检查

在 apps/matrix 下运行 `node tests/smoke.cjs`（Node.js 18+）。测试用最小 DOM 替身检查视图、筛选、搜索、弹窗和导出触发，不覆盖实际浏览器布局。撤回本目录即可移除预览，无存储迁移。
