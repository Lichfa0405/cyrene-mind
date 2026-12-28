# Matrix-02C 独立合成验收回执

基线 Mind `0c70cae2cbb4279e4d3759fed6da7936be7b35af`；公开 Memory schema 参考 `183e52bd1ebc5e60adeda0511d9b4e128ad333c3`。本单只改 `apps/matrix/`；未接触生产、用户电脑、真实聊天或模型。

## 测试对照

| 项目 | 基线 | 候选 |
| --- | ---: | ---: |
| Matrix 既有 Python + 新测试 | 11/11 | 49/49（新增 38） |
| 冻结独立 HTTP 15 项 | 1 通过、14 方法失败（21 断言/子测试失败：旧版无新接口） | 15/15 |
| 新增 Python 测试优化模式 `-O` | 不适用 | 38/38 |
| 独立 adapter 反例 | 中间候选 7/9 | 9/9 |
| 独立 HTTP 撤权竞态 | 中间候选短暂改 owner 后恢复，旧请求 200 | 新旧请求 403，重启前不复权 |
| 独立真实 HTTP 合成演示 | 不适用 | 12/12 |
| Mind Core | 780/780 | 780/780 |
| Demiurge | 675/675 | 675/675 |
| 既有 Node smoke | PASS | PASS |
| Chromium 合成接口浏览器 | 不适用 | PASS，桌面/移动端 |
| 实际 Matrix Python + Chromium | 不适用 | PASS，桌面/移动端、登录/分页/高亮/来源跳转/撤权清除 |

基线 Node smoke 第一次从错误 cwd 执行读不到 frontend/snapshot.js；按原文档 `cd apps/matrix` 后通过。保留原日志，不计为产品失败。候选 Core/Demiurge 只读组件无改动，全量均绿。既有 server.py 登录 HTML 字符串 Ruff UP031 仍在；新增 Python 文件检查通过。`git diff --check` 通过。

## 独立整改证据

- 真实 Memory `auto_facts` 全局 `(kind,value)` 唯一约束可让来源字段被其他主体覆盖。仅投影事实值，附加同主体的明示事件关联和事实字面证据条件；不回显 surface/session/hits/last_seen。无法确认则排除。
- 反思 legacy 内容摘要验证遵循真实 ID 顺序；现代工作批次必须核验 raw_ids、event_ids、占用、模式/状态、manifest 和摘要一致性，矛盾时拒绝建立关系。raw 和 event ID 永不以编号/同文/时间推测。
- 中间 HTTP 候选观察到 owner A→B 失效后 A 恢复会使旧请求/新请求复权。修正为已观察到授权失效时正文永久关闭至明确重启；并用授权代次、令牌轮换序列化和返回前复核防止迟到交付。已发送的数据无法撤回，未被任何请求观察到的瞬时外部配置修改不是已验证保证。
- 确认只读源数据库数据和字节不变；WAL 测试读取已提交 WAL 内容，不执行写操作，既有写者的锁仍由进程持有。没有文件系统级保证或实机活跃 WAL 数据库验收。
- 真实浏览器使用生成的 72 条事件和其他分类，验证授权 Cookie、同主体搜索、XSS 字面显示、raw 101↔event 1 双向真实关系、授权失效后清理正文及筛选输入、无 URL/持久缓存/服务器正文日志、多个合成数据库 SHA 不变。真实浏览器使用的是 loopback HTTP 合成演示；**不代表生产 HTTPS 已验收。**

## 复跑

```sh
python3 -m unittest discover -s apps/matrix/tests -p 'test_*.py'
python3 -O -m unittest discover -s apps/matrix/tests -p 'test_memory*.py'
python3 apps/matrix/docs/verify_memory_demo.py
(cd apps/matrix && node tests/smoke.cjs)
python3 -m pytest -q
(cd components/demiurge && python3 -m pytest -q)
# 需已安装 Playwright 和 Chromium，可提供本机合成测试用二进制路径：
MATRIX_CHROMIUM=/path/to/chromium MATRIX_SCREENSHOTS=/tmp/matrix-shots node apps/matrix/tests/memory_center_real_browser.cjs
(cd apps/matrix && MATRIX_CHROMIUM=/path/to/chromium node tests/memory_center_browser.cjs)
```

第一版仅浏览 Memory 当前数据表，独立以固定 SQL/read-only 读取，未增加向量模型/跨项目授权/ZIP 正文恢复/任务执行/编辑/删除/写回/正文批量导出。真实 HTTPS 代理、日志配置、账号授权、历史库关系完整率和性能需负责人另行确认。正文默认关闭；聚合统计可独立启动。具体接口、生成样例和停用方式见 [MATRIX-02C.md](MATRIX-02C.md)；来源调查见 [ASSET-AUDIT-02C.md](ASSET-AUDIT-02C.md)。

结论：合成与独立宿主候选 GO；真实数据、部署和启用正文 HOLD。交 GPT 审查后由负责人决定。
