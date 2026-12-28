# Matrix-02C 资产调查与复用边界

- Mind 开发基线：`0c70cae2cbb4279e4d3759fed6da7936be7b35af`
- Memory 公开 main 调查版本：`183e52bd1ebc5e60adeda0511d9b4e128ad333c3`
- 仅查看公开源码，并在内存 SQLite 执行从实际 DDL/UPSERT 提取的合成反例；未访问生产、用户电脑、真实聊天或模型。

## 当前调用关系

Matrix 独立 HTTP 服务（`apps/matrix/backend/server.py`）→ 固定 `API_ROUTES` → `MatrixAggregator`（独立 SQLite mode=ro/query_only）→ 已配置的 Memory/Core/thinker 数据库。Matrix 前端是同源静态 HTML/CSS/JS，不依赖 AstrBot 或 Memory 进程；现有生产拓扑文档为 HTTPS → Caddy → loopback Matrix。认证沿用 Matrix 自己的 token / Cookie / 令牌轮换 / 紧急撤销哨兵、Host / Origin 检查；正文不可走无认证的静态数据，也不使用 Memory bridge token。

Memory `standalone.py` → `LocalChat.dashboard()`（普通 dashboard 路由取得宿主 lock）→ `CyrenePageApi` 的 GET/POST handler → `CyreneStorage`。它已有 L0、L1、L2、raw_logs、relationship、tasks、archives 浏览，但不具备统一可筛选分页与严格独立只读保证：
- `page_api.py::_owner` 在缺失配置时落到内置默认；Matrix 不应这样退回。
- `CyreneStorage.__init__/_init_db` 可迁库、`_conn` 尝试设置 WAL；不可用作只读 Matrix adapter。
- L1 默认最多 20 条；L2/raw_logs 固定最多 200 条；不适合可分页全库导航。页面还注册修改、删除、总结（可能模型调用）路由，不能马虎复用。
- `get_archives()` 枚举全目录 ZIP；`search_archives()` 读 ZIP 内正文而没有统一的主体校验；不用于 Matrix v1。
- `thinker/memory_access.py` 和 `demiurge_r24` 的 MemoryPort 需要针对思考任务先绑定引用白名单，字符预算下可能排除整条记录，不能作为无限历史浏览的总数。可借鉴固定字段/参数化 SQL/owner / 时间 /明确 link 的约束，不能伪造思考范围或把模型材料数当数据库总数。

因此复用 Matrix 主体配置、认证和连接约束、Memory 公开真实 schema 的字段语义；不依赖生产宿主或引入新模型。

## 存储映射与可信来源

| 来源 | 主体列 | 合法内容 | 时间 | 可信追溯边界 |
| --- | --- | --- | --- | --- |
| event_stream | user_id | content，kind，role，source | created_at | id 属 event 命名空间；ref 可能是工具原文文件指针/历史 raw:id；禁止打开任意文件或直接认定 raw/event 等号 |
| l0_profile | user_id | category/key/value/confidence | created_at/updated_at | 无事件外键；不猜来源 |
| l1_working | user_id | key/value | updated_at（可空） | 无事件外键 |
| l2_events | user_id | content/sentiment/tags/emotion_note/importance | event_time/created_at | 无事件外键；event_time 不是源事件 ID |
| tasks | user_id | title/summary/status | created_at/updated_at | 无事件外键 |
| relationship_state | user_id | stage/recent_mood | updated_at | 行主键为用户；无公开跨层来源关系 |
| auto_facts | user_id | kind/value（安全缩减投影） | 经授权证实的来源事件 created_at | event_id 为事件关联候选，只有同一授权主体真实存在且原文含字面事实值时才展示；全局唯一键危险见下 |
| raw_logs（如选用） | user_id | role/content | created_at | raw_id 独立命名空间，只有真实写入的 reflection_raw_event_links 且两端内容哈希通过才允许关联 event_id |
| reflection_batches | user_id | batch_id/state | created_at/updated_at | raw_ids 是 raw IDs，不是 event IDs。原始记录已删除时显示不可追溯。不要展示 error/content_hash 作为内容 |
| reflection_work | owner | request_id/mode/state | 无明确 created_at，expires_at 是租约到期 | 现代反思原料权威表；event_ids 为经权威领取验证的事件集，不等于已产生正式记忆。不要曝光 token、manifest、完整回执或 hold_reason 中的任意数据 |
| archive_batches | user_id | archive_id/state/source_kind | created_at/committed_at | source_ids 在 source_kind=raw_logs 时为 raw IDs；归档元数据不是正文可用的保证；不读取/曝光 zip_path |

`reflection_raw_event_links` 来自 Memory `storage.py::_ensure_raw_event_links`；`resolve_reflection_raw_ids` 在同一事务重查 raw/event owner、固定字段 SHA256、kind=chat/source=live、role 与 content。任何源缺失、篡改、外主或摘要不一致均拒绝。旧 backfill_events 对 raw:id 的记载并不创建这条可信关联。`reflection_authority` 的工作记录体现占用/评审处理，不是自动写回或来源完整性承诺。若某关系未实现可靠核验，页面应明确“暂无可确认来源”，而非数字/文本/时间猜测。

所有上述主体字段在实际公开 DDL 中为 TEXT（除部分可 NULL），默认 BINARY；主体过滤仍需使用严格 TEXT 类型、BINARY 比对，避免非标准历史库中 NOCASE/数值类型产生变体命中。未知表、未知列、缺失主体或无法明确归属的记录返回不可用或排除，不展示全局信息。生产字段及数据未在本轮直接验证。

## auto_facts 跨主体污染反例（已执行）

旧 Memory schema 的 UNIQUE(kind,value) 不包含 user_id。实际 `add_auto_fact` 冲突只更新 surface/session/event_id/hits/last_seen，不更新原 owner；`backfill_facts` 冲突甚至只更新 hits/last_seen。合成测试使用真实字面 SQL：

1. owner 写入 fixture-value；另一个主体写入同 kind/value。按 owner 查询仍能得到一行，但包含另主体的 surface/session/event_id。
2. owner 再写恢复 event_id，然后另主体经 backfill 更新。此时 event_id 已指向 owner 仍不能证明 hits/last_seen 属于 owner。
3. 已实现 v1 保守缩减：只展示 kind/value，必须能证明同 owner 的现存关联 event，且原文含字面事实值；来源日期使用该 event 的 created_at。无法核验则整条屏蔽，可用性统计只反映此安全子集。省略可能受其他主体影响的 surface/session/hits/last_seen。

脚本 `probe_source_schema.py` 从固定公开 Memory 源文件解析 DDL/UPSERT，在 :memory: 中测试，不依赖宿主、不访问本机已有 DB。结果见 `source-probe.log`。

## HTTP/浏览器注意事项

- 正文能力默认关闭、独立显式配置；关闭时不读正文，不以空列表伪装关闭。主体只来自 Matrix 的服务端配置，所有 list/detail/related 单独执行同一授权和过滤。
- 现有 HTTPS 文档的 loopback + 受信 TLS 反向代理 + MATRIX_COOKIE_SECURE=1 是部署前提，不从未经验证的 X-Forwarded-Proto 推断。合成 loopback 可显式测试；生产实际 TLS/代理日志需独立实机验收。
- 所有正文/搜索关键词与详情引用均无持久浏览器缓存，查询参数不写日志；固定路由避免用户正文进入 path 日志。No-store、no-referrer、nosniff；没有批量导出或第三方依赖。前端内容按文本渲染，高亮分割 text node + mark，不执行 HTML。
- 切换查询、认证失效与撤销时清除上一页正文，防止旧响应覆盖新状态；已经交付给浏览器的数据无法从用户设备撤回。正文范围变化按现有 Matrix 令牌/配置边界进行，真实撤销与实际 HTTPS 尚需隔离宿主复验。

## 第二轮规模与来源调查补充

负责人追加的宿主调查指出：原始事件与 raw 均应考虑多主体共库；向量表
没有独立用户列；旧接口固定最多 200 条；任意列举归档目录有风险；Core
历史存在不同身份口径。上述结果与固定公开源码一致，但本轮未连接生产
数据库，不能将其说成本次实际库结构、数据分布或性能的复验。

- 正文所有分类仍逐条按服务端固定 Memory owner 的 TEXT/BINARY 过滤，详情、
  关系两端及真实来源校验同样受限。Core 聚合继续原有独立 subject 解析，
  不将历史 Core 记录用于 Memory 补全。向量服务仅在旧聚合查询中经
  record_type / record_id 关联 event/L0/L1/L2 的已授权原记录计数；
  不开放向量、正文或关联记录明细；旧聚合此次也加严格 TEXT/BINARY owner
  比对、向量类型 discriminator 和两端整数 ID 校验。Core 仅精确匹配原
  配置 subject，保留原先明确 subject 映射规则；未改变其他可选模块的归属语义。
  自动事实旧聚合时间使用 owner 行的 first_seen 最大值、缺字段返回 null，
  避免共享 UPSERT 的 last_seen 混入其他主体活动时间。
- 新浏览器分页使用服务端稳定续读游标，旧页号接口兼容。精确总数和分类
  统计仅在首批游标查询重新计算，不重复跑全量 OFFSET。每个读请求仍受
  既有权限、显式开关、TLS 前提与有界输出约束；不修改业务表、增加索引
  或扩大归档/主体授权。
- SQLite 关键词检索和 UNION 排序仍可能随数据量增加扫描；冻结的合成
  性能结果仅代表测试条件，真实大库须在负责人获批后隔离测量。参见
  [游标合约](MATRIX-02C.md#游标分页浏览器默认)。

## 未验证事项

本报告的源码分析不代表用户部署中实际表版本、生产 SQLite/WAL sidecar 权限、真实来源链接完整性、HTTPS 反代日志及缓存行为、性能或真实记忆可用性。所有实机工作仍在授权之外；只在合成环境提供入口复验，保留 02B 独立统计能力及停用/回滚方案。
