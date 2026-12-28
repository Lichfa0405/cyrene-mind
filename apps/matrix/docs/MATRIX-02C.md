# Matrix-02C · 独立只读记忆中心

本候选基于 Mind `0c70cae2cbb4279e4d3759fed6da7936be7b35af`，仅在
`apps/matrix/` 内扩展既有独立宿主。公开 Memory 参考版本
`183e52bd1ebc5e60adeda0511d9b4e128ad333c3`。不要求 AstrBot、独立
Memory 宿主或任何真实模型同时运行，不改变业务记忆库结构。

## 启动合成演示

在仓库根目录，以独立临时目录启动。生成器严格拒绝已有目标目录，
不会读取已有数据库或配置，并仅包含合成文字及主体隔离反例。

```sh
DEMO="$(mktemp -d)/matrix02c"
python3 apps/matrix/docs/make_memory_demo.py "$DEMO"

# 只含合成数据的本机演示；不监听 LAN/公网。
# 清除可能来自环境的真实访问令牌及试点命名空间。
env -u MATRIX_ACCESS_TOKEN -u MATRIX_PILOT_OWNER_NAMESPACE -u MATRIX_DEPLOY_COMMIT_FILE \
  MATRIX_MEMORY_BODY_ENABLED=1 MATRIX_COOKIE_SECURE=1 \
  MATRIX_REVOKE_FILE="$DEMO/token.revoke" \
  python3 apps/matrix/backend/server.py \
  --host 127.0.0.1 --port 18766 \
  --db-dir "$DEMO/data" --prod-config "$DEMO/demo.json" \
  --token-file "$DEMO/token" \
  --allowed-hosts 127.0.0.1:18766,localhost:18766,localhost:18443
```

在另一个终端读取生成的本机合成登录令牌（不要保存至浏览器密码管理器、
共享屏幕或公开日志）：

```sh
# DEMO 换成上一步创建的临时目录
cat "$DEMO/token"
```

本机浏览器可访问 `http://localhost:18766/` 进行纯合成演示（支持
localhost Secure Cookie 的浏览器可能允许该测试入口）。**这不是生产
安全传输验证。** 若浏览器不接受该 Cookie，或要实际验证 TLS，请在
隔离环境中使用已有可信 HTTPS 反代。例如已安装的 Caddy 可使用以下
单独配置（仅本机、内部测试 CA；不修改现有 Caddy 服务或防火墙）：

```caddy
{
    auto_https disable_redirects
    admin off
}
https://localhost:18443 {
    bind 127.0.0.1
    tls internal
    reverse_proxy 127.0.0.1:18766
}
```

在测试浏览器已明确信任该测试 CA 的环境打开 `https://localhost:18443/`。
本机合成演示也可直接使用 Bearer 通过 HTTP 调用 API，**不得以此替代
真实数据的 HTTPS 入口**。下面是能力检查与首次检索：

```sh
TOKEN="$(cat "$DEMO/token")"
curl -fsS -H "Authorization: Bearer $TOKEN" \
  http://127.0.0.1:18766/matrix/api/memory-center/capabilities
curl -fsS -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  --data '{"kind":"all","q":"英语","pagination":"cursor","cursor":null,"limit":20}' \
  http://127.0.0.1:18766/matrix/api/memory-center/search
unset TOKEN
```

演示建议：先查看原统计总览；打开记忆中心，按日期浏览 72 条多个来源的
事件、搜索“英语”、换页、查看各层分类与自动事实详情。原始记录
`raw_logs:101` 和 `event_stream:1` 刻意不同号但有真实存储的哈希绑定；
归档样例仅含批次元数据，原文已不在可用实时表，不能打开 ZIP 或伪造内容。
事件 #1 包含 HTML 字符串，页面必须原样以普通文本呈现；另一个主体的
`FOREIGN_SENTINEL` 不得出现在搜索、列表或详情中。Core、Thinker
合成附表为合法空表，运行状态显示独立宿主/ AstrBot 不在运行是正常的。

## HTTP 合约

所有新增专用接口都需要认证，使用既有 Host 白名单、Origin 检查、
Cookie 或 Bearer；调用方不能指定账户/主体、SQL、文件路径等。
旧聚合接口不返回任何新增正文。

| 请求 | 参数及用途 |
| --- | --- |
| GET `/matrix/api/memory-center/capabilities` | 无参数；`enabled`、分类可用性/数量及来源，开启正文时提供 `cursor_pagination: true` 能力；正文关闭时仅返回空能力。 |
| POST `/matrix/api/memory-center/search` | JSON 可选键 `q,start,end,kind,source,limit,pagination,cursor,page`；按字面关键词、日期、分类、来源与分页检索。 |
| POST `/matrix/api/memory-center/detail` | JSON 必须恰好包含 `kind,id`；仅返回已授权记录及可证实的关系。 |

POST 在此仅为只读 RPC，让搜索文字和详情 ID 不进入 URL
查询串；不存在对应的写入语义。要求 `Content-Type: application/json`
（可带 UTF-8），JSON 为对象且不超过 8192 字节；重复键、未知字段和 URL
查询串不接受。响应带 `Cache-Control: no-store`，错误不返回原始数据、
SQL 或路径。401 未认证、403 授权或开关拒绝、400 输入非法、404 找不到
已授权记录、405 方法错误、503 数据源不可用。禁止客户端拿其他主体 ID
试探是否存在。页面上看到的“未配置/不可用”和“正常但零条”不是同一种状态。

### 分类和来源口径

| 分类 | 数据表 | 语义和可确认的追溯 |
| --- | --- | --- |
| 原始事件 | event_stream | 时间、角色、事件 kind、真实 source；自身为证据，普通 `ref` 字符串不能据此自动追查其他库或文件。 |
| L0 长期画像 | l0_profile | category/key/value、创建与更新时间；缺少明确外键时不承诺来源事件。 |
| L1 工作记忆 | l1_working | key/value、更新时间；区分缺失的创建时间。 |
| L2 情节记忆 | l2_events | content、创建时间及独立的 event_time 事件发生时间；不能因同文或近时猜测原始事件。 |
| 自动事实 | auto_facts | 仅限事实归属和其已授权来源事件可证明的安全内容；原表按 kind/value 全局唯一，历史命中数/表面文本可能混主体，不把不安全字段带出。 |
| 关系状态 | relationship_state | 当前 stage、近期 mood、更新时间；缺失时间不合成。 |
| 任务 | tasks | title/status/summary、创建与更新时间；不是外部动作执行记录。 |
| 反思 | reflection_batches / reflection_work | 仅已授权的批次/工作状态及可验证材料引用；不打开模型日志或执行令牌。 |
| 归档 | archive_batches | 批次元数据；不读取 ZIP，不回填已经删除的 raw 内容，不显示宿主文件路径。 |
| 原始流水 | raw_logs | 作为可用的证据来源；raw ID 与 event ID 是不同命名空间，不能只靠编号相同建立关系。 |

仅使用存储层真实明确的授权关系、关联行及可验证指纹；缺失、冲突、
被归档移除、其他主体或无法确认的关系显示未知/不可用。正文源只来自受授权
的 Memory 记录；Core 历史不是 Memory 的替代来源，不会根据历史主体、标题、
编号或内容猜测映射。无主体列的 embeddings 仅保留原聚合界面经来源记录归属
关联后的统计，不返回向量、正文或其他主体的记录元数据。

列表预览最多 600 字符，关键词筛选时尽可能围绕首次匹配处生成摘要；
详情最多 65536 字符、每页最多 100 条、API 关键词最多 500 字符（浏览器输入另有限制）。
日历日期及未明确时区的日期时间按 UTC 筛选，日期结束日包含整天；无可靠日期的条目不会出现在时间范围筛选结果内。
关键词为受限的 SQLite 文本检索，不是新的向量或付费语义模型；未声称覆盖
所有中文同义词/改写。

### 游标分页（浏览器默认）

原先 Memory 页面 API 对 L2、原始流水有固定 200 条上限；Matrix 不复用
该截断。第一版正文支持完整筛选后分页，不将全部记录装入浏览器。宿主
数据库规模增长后，游标避免深页 OFFSET 跳过前面大量结果，同时避免
每次继续加载都重复计算精确总数与分类统计。**未增加业务表、数据库索引、
迁移或写入**；SQLite 仍可能因 UNION、计算排序键、字面关键词过滤和现有
索引不足而扫描/排序，不能承诺每次只读取一页数据，也未声称真实宿主性能
达到特定延迟。

第一次请求（无游标）：

```json
{"pagination":"cursor","cursor":null,"q":"英语","kind":"all","start":null,"end":null,"source":null,"limit":20}
```

- 返回当前读取事务内符合筛选的 `items`、精确 `total`、分类及来源信息，
  以及 `has_more` / `next_cursor`。游标响应没有 `page` 字段。
- 若继续读取，使用上一次响应的 `next_cursor`，保持同一认证会话、同样
  的规范化筛选值与 `limit`，并设置 `pagination:"cursor"`；不要传
  `page`。后续响应 `total:null`、分类 `count:null`（仍含可用状态）、`sources:[]`；不重新计算总数和完整来源统计，浏览器保留首批值，
  并标示它是首次查询计数。最后一页无下一游标。
- 游标为随机不透明引用，经 HMAC-SHA256 认证并限制在服务端的进程内
  有界注册表（1024 项，每项有效 15 分钟）；绑定当前认证主体与授权代次、
  固定 Memory owner、分页参数及筛选指纹。游标字符串不携带可直接解读
  的正文、关键词或记录编号；不写入 URL、日志、数据库或浏览器持久存储。
  篡改、过期、被淘汰、改变筛选/授权会话或重启后旧游标无效，返回
  `400 invalid_cursor`；撤权/未认证仍按 403/401 拒绝。重新执行首批
  查询即可恢复，不绕过授权，不自动扩大检索。
- 向后兼容：已有脚本省略 `pagination` 使用原 `page` / `limit`
  模式（或显式 `pagination:"offset"`，页码最多 10000），每页仍返回精确计数及分类。禁止在游标模式混用
  `page`。浏览器默认只采用游标链，不提供按任意大页号跳转。

分页不是跨请求静态快照：每次检索/计数/详情只能保证各自读取事务的
实际状态。顺序为原始创建时间（缺失时更新时间）降序，未知/非法日期
排最后；时间相同时分类 BINARY 升序、记录编号 BINARY 降序，游标
推进此原始排序键而非显示格式化日期。固定不变的记录按稳定顺序续读；
新插入较新的历史项不会被
OFFSET 推移重排到后续页，宜重新搜索查看新增。删除、回填老日期、
修改时间/筛选字段、缺失时间修复、记录内容更新都可能让后续页可见性、
首批总数、位置变化；不承诺跨请求的全量快照或恰好一次浏览。


## 权限和安全传输

- 正文默认关闭；显式设置 `MATRIX_MEMORY_BODY_ENABLED=1`（或
  `--memory-body-enabled`）才启用。启用状态要求
  `MATRIX_COOKIE_SECURE=1` 和字面 IPv4 loopback 监听；不从
  不可信的 `X-Forwarded-Proto` 推断 TLS。**Secure Cookie 配置不是
  加密传输本身**；正式接线需实际可信 HTTPS 及反代与后端的本地信任边界。
  参见原 [HTTPS 说明](../HTTPS_DEPLOYMENT.md)。不经公开 HTTP 或局域网
  直连打开记忆正文。HTTPS 接线、域名、证书和公网访问不在本轮开发授权内。
- 记忆主体绑定在服务器配置 `owner_user_id`，不是 Core 的 `subject_id`；
  缺失或无效配置拒绝，无猜测/全局兜底。正文请求在读取前和交付前复核
  当前授权，令牌轮换/撤销或配置失效时拒绝。如果服务观察到了主体配置变更、
缺失或无效，则锁定正文拒绝状态，不能仅通过恢复配置复活原会话；需明确重启。
该机制不承诺捕获两次核验之间从未被观察到的短暂配置变更；运维撤权
应使用紧急撤销哨兵并按正式停用/轮换流程操作。本地操作系统与数据库文件
  管理员仍属于信任边界。
- 退出、注销全部、令牌轮换与紧急撤销哨兵沿用 02B。撤权可阻止之后的
  交付，但已合法发送、已被用户复制或截图的内容无法远程收回。后端到
  连接实际送出存在最后的不可撤销网络边界。
- 正文使用 SQLite 只读连接；不建表、不迁移、不写回，不打开任意路径。
  活跃 WAL 的只读连接可能使用 SQLite 管理的 WAL/SHM 文件；正式目录
  权限与并发写者行为仍需在获批环境单独验收，而非直接指向生产。
- 所有正文按不可信文本渲染；高亮不通过拼接 HTML。无正文批量导出；
  02B 原有的聚合汇总导出只含旧总览结构，与正文数据分开。
- 不将正文或搜索内容写入浏览器持久存储和访问日志；代理配置同样需要
  禁止记录请求正文、认证头、Cookie，以及对这些专用路由的 URI 查询串
  或诊断转储。避免第三方分析/扩展拦截以及浏览器自动填充敏感查询。
  `no-store` 不保证客户端操作系统或浏览器扩展不保存内容。
- 本轮不扩展项目共享规则、自动反思消费、编辑、删除、写回、任务执行、
  批量导出、真实模型；新 UI 是浏览入口，不是新授权来源。

## 验收与停用

从干净的候选检出运行：

```sh
python3 -m unittest discover -s apps/matrix/tests -p 'test_*.py'
(cd apps/matrix && node tests/smoke.cjs)
python3 apps/matrix/docs/verify_memory_demo.py
```

再用上方合成脚本做桌面和移动端演示。验证关闭状态仍可看到旧统计；
未登录拒绝新端点；其他主体的同名记录/篡改 ID 拒绝返回；筛选、分页、
来源追溯与 HTML 字符串安全呈现；撤销后新的查询不再返回正文；对
合成数据库前后做记录和文件哈希校验。未启用任何真实模型。

回滚：停止本次隔离 Matrix 进程；取消 `MATRIX_MEMORY_BODY_ENABLED=1`
以及 CLI 的 `--memory-body-enabled` 后重启旧版或同一候选，正文恢复
关闭。运维要撤销现有会话时先建立撤销哨兵，按原机制轮换令牌；
反代变更（若后续独立获批）按运维备份回滚。演示数据可在停止后仅移除
本次生成目录；不要递归清理真实宿主目录。数据库无新迁移，原运行时
无需修改数据来回退；本候选未在生产部署。
