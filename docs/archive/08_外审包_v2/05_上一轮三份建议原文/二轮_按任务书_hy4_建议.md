# 外部架构评审建议 · cyrene-memory

> 评审对象：`记忆系统重构_外审包_1129.zip` 内 `02_外部评审任务书.md` 所列五处短板及未被点名的问题
> 依据：01 / 03 / 04 / 05 / 00、`cyrene-memory/` 源码快照（main.py 1389 行、storage.py 492 行）、包内 `PLAN_v2.1.md`、`CHANGELOG.md`
> 口径：行号均指本包快照；包内无数据库、日志、运行配置，凡涉及运行态的结论一律标注「需实测确认」

---

## 零 · 结论先行：01 里有四条判断是错的

任务书说这一节比提新建议更有价值，所以放在最前面。以下四条都不是措辞问题，是**会导致做错事**的判断错误。

### 错判 A · 「检索只有向量一条腿，缺关键词精确命中层」—— 不成立

关键词层早就存在，而且不止一处：

| 位置 | 已有能力 |
| :--- | :--- |
| `main.py:184`、`221–256` | `_recall_l2` 注释即「混合召回：关键词 + 向量语义」，三级关键词兜底：AND LIKE → OR LIKE（命中 ≥2 token）→ 高 importance 兜底 |
| `main.py:284`、`321–330` | `_recall_l1`「向量优先，关键词兜底」，`key/value LIKE` |
| `main.py:1273–1319` | `cyrene_get`，工具描述明写「取路径、端口、接口、配置项这类常量时用它」，三层表精确/模糊查 |
| `storage.py:288` | `search_l2(keyword)` 又一份关键词查询（当前无人调用） |
| `PLAN_v2.1.md:133–138` | 11-20 已对同一条建议给出「已有，驳回」 |

**真正的病灶**是 `main.py:216` 的 `if vec_hits: rows = ...` 与 `main.py:221` 的 `if not rows:`——关键词层被写成了「向量没命中才回退」的 fallback，而不是并行的第二条腿。问「机械硬盘归档路径」时向量必然命中一堆语义相近的偏好，`vec_hits` 非空，关键词层**一次都不会执行**。这才是 11-29 那次实测失败的机制。

因此 01 开的药方（新建 FTS5 索引）方向偏了：不缺索引，缺的是分支结构。顺带纠正 05 问题 2 的前提——现有层是 `LIKE '%token%'` 子串匹配，**根本不经过分词器**，`unicode61` 对中文无效、trigram 体积大这套讨论在此不适用。`_extract_tokens`（`main.py:106`）把连续中文整段当成一个 token（`[\u4e00-\u9fa5]{2,}`），「机械硬盘归档路径」整串是一枚 token，且匹配方向是拿 query token 去记忆内容里找，措辞稍变就两边落空——专名召回失败的根因在这里，不在有没有 FTS5。

### 错判 B · 「L1 只进不出 / use_count、last_used_at 无人写入 / 渐淡只是字段不是行为」—— 三处全不成立

- **写入点存在**：`main.py:268–274`（L2）、`main.py:347–352`（L1）都在 `UPDATE ... SET last_used_at = ?, use_count = COALESCE(use_count,0)+1`。
- **行为存在**：`_freshness`（`main.py:117–130`）已接入 `_recall_l2:263` 与 `_recall_l1:338` 的 `score = 相关度 × 新鲜度` 重排，半衰期 7/45 天、地板 0.30。
- **出口存在**：`_run_reflection:1131–1169` 按活跃度归档并物理 DELETE；`page_api.move_l0`（`page_api.py:160–179`）支持 L0→L1/L2；`cyrene_update_working_memory` 的 `old_key` 融合删除（`main.py:1371`）；L0 超限降级 L1（`main.py:1072`、`:743`）。
- `PLAN_v2.1.md:101–109` 明确写着「P1-5 无分层 use-based strength —— **已完成，驳回**」。

01 是 11-29 新写的，却把 11-20 已驳回的旧判断连同差距三一起重新列进 P0/P2。这不是记忆问题，是**文档回退**：先核对 `PLAN_v2.1.md` 再定优先级，能省掉两项无效工程。真正缺的只有「L1→L0 晋升」和「沉淀常量文件」两个出口（见建议 9）。

### 错判 C · 「固定内容与浮动内容混在同一段，一起放在最前面」—— 描述与代码不符，补法也没抓到机制

`main.py:502–508` 白纸黑字写着「固定顺序注入：不参与相关度排序，保证每轮注入块逐字一致 → 保护 LLM 前缀缓存」，L0 已按 `(category, key)` 确定性排序；`_rank_l0`（`main.py:132`）全项目仅定义、无任何调用（已逐个 grep 确认），是死代码。CHANGELOG v2.0.0 的「按相关度浮现」在 11-29 15:03 的 main.py 里已被替换，而 01（17:50 核查）仍按旧版描述写。

**波动的真正来源是共享预算池**：`take()`（`main.py:449–459`）所有段共用 `remaining[0]`，而任务黑板（`:465–473`）和关系状态（`:476–480`）这两段浮动内容**排在固定段之前**，逐轮先扣预算，导致后面 L0 固定段能装几行随之漂移；`:588–589` 又按 `max_chars` 硬截断并在尾部追加「已截断」，块尾也在变。所以「拆成前后两段」方向不错但不解决耦合——只要共享预算和硬截断还在，拆完照样漂。

另外，「逐轮字符数波动 572 ⇒ 前缀缓存不稳」这个推理不严谨：KV 缓存按 token 前缀逐字匹配，**长度不同本身不会让缓存失效**，决定命中率的是「连续两轮的最长公共前缀长度」。建议 10 给出可测的替代指标。

### 错判 D · 「被丢弃的对话彻底消失，插件没在丢弃前做任何抢救」—— 不成立

`on_llm_response`（`main.py:674–676`）已经把每轮完整 user/assistant 原文写进 `raw_logs`；`append_raw_log`（`storage.py:160–175`）超 100 条触发 `_archive_l1_batch`（`:177–226`）打包成 zip 全文保留；`search_archives`（`:415–446`）能按关键词从 zip 逐字搜回。**影子对话副本早就有，不需要再建一份。**

原文没消失，是**对模型不可达**：`search_archives` 全项目只在面板 `page_api.summarize_l0`（`page_api.py:147`）被调用；`cyrene_search`（`main.py:1229–1270`）只走 `_recall_l1/_recall_l2`，既不查 `raw_logs` 也不查归档。于是 05 问题 4（挂宿主截断器钩子）和问题 5（做确定性抽取器 / 上小模型）都是伪需求——把检索通道打通即可，零模型调用、不碰 `req.messages`、无配对风险。这条能直接把 P1 从「最重的一项」降成 25 行改动。

### 口径存疑（需实测确认，不算判错）

| 项 | 代码 / schema | 01 / 04 | 说明 |
| :--- | :--- | :--- | :--- |
| `max_chars` | `main.py:29` 默认 **1200**；`_conf_schema.json:63` 默认 **1500** | 硬上限 **3500**、实测均值 2800 | 三处不一致，运行配置里显然手设过；配置一旦被重置/重载到默认，注入腰斩且 01 的预算结论失效 |
| 反思触发条数 | `main.py:681`、`_conf_schema.json:79` 默认 **15** | 每 **10** 条 | 同上，需读实际配置 |
| L0 注入量 | `main.py:512–515` 按 0.38 预算截断，且「故意丢弃未进块的浮动条目」 | 「L0 全量 37 条常驻」 | 05 问题 1 的前提不成立 |
| 工具可见性 | 硬约束一 | — | 人设 `cyrene_private` 的 tools 白名单是否含 `cyrene_get` / `cyrene_search`，包内无凭据，**需实测确认**；若 `cyrene_get` 不在白名单，错判 A 里「精确读取可用」要打折 |
| 钩子触发次数 | 04 说每轮一次 | — | 若工具循环内 `on_llm_request` 重复触发，`main.py:63` 会把记忆块反复叠加进 `req.prompt`，**需实测确认**（当前代码无防重入） |

---

## 一 · 建议列表（10 条，按收益 / 成本比排序）

五处短板里，P0 两条落在第 1、4 条，P1 落在第 3 条，P2 两条落在第 9 条；第 2、5、6、7、8 条是源码里没被点名但确定存在的问题。

### 1 · 把关键词层从 fallback 提升为并行腿

**问题**：向量一命中就把关键词层短路掉，专名查询永远拿不到字面命中的那条常量。

**证据**：`main.py:216`（`if vec_hits: rows = ...`）、`main.py:221`（`if not rows:`）、`main.py:314`（`if cand_sim:`）、`main.py:321`（`if not rows and tokens`）；`_extract_tokens` 在 `main.py:106`；`_recall_l2` 现有三级关键词 SQL 在 `main.py:222–256`。

**改法**：在 `_recall_l2` 里把 `:222–256` 抽成 `_keyword_hits_l2(conn, user_id, tokens) -> list[Row]`，**无论 `vec_hits` 是否为空都执行**；候选集合改为 `vec_hits ∪ kw_hits` 按 id 去重，`cand_sim` 里关键词命中项补一个固定高分（如 0.95），使 `main.py:262–264` 的重排自然把它顶到前 3；`_recall_l1` 同样把 `:321–330` 从 `if not rows` 改成无条件执行、结果按 id 合并。融合策略用「关键词命中直出置顶 + 向量补位」，不要上 RRF——两路分数尺度不同但这里不需要可比，置顶即可。顺带改 `_extract_tokens`：中文改 2-gram 切片（「机械硬盘归档路径」→ 机械/械硬/硬盘/盘归/归档/档路/路径），并加反向匹配（记忆 `key` 的片段出现在 query 中也算命中），英文数字 token 保留原样以保住路径、端口、报错码。不新建表、不建 FTS5 索引。

**风险与工作量**：不改 `req.contexts` / `req.messages`，**无配对风险**；关键词置顶会让浮动段内容变化，但只影响浮动段范围内的缓存，前提是第 4 条先把两段隔离（实施顺序：4 → 1）。不动表结构，无需数据迁移。约 30–45 行。

### 2 · 反思触发加并发去重

**问题**：反思是异步长任务，标记已反思却发生在模型返回之后，下一轮对话会用同一批消息再起一个反思。

**证据**：`main.py:682–685`（每轮 `len(unreflected) >= trigger_count` 即 `asyncio.create_task`）；`mark_l1_reflected` 在 `main.py:1129`，位于 `_call_llm_with_retry` 之后，而后者单次超时 90s、最多 `max_retries × providers` 次（`main.py:1173–1227`）。

**改法**：`__init__` 加 `self._reflection_in_flight = set()`；`on_llm_response:683` 触发前 `if user_id in self._reflection_in_flight: return`；`_run_reflection` 用 `try/finally` 在入口 `add(user_id)`、出口 `discard(user_id)`。L2 侧已有语义去重（`main.py:1095–1113`）能挡一部分重复，但 L1 降级条目（`main.py:1072`）无去重，会实打实长脏数据。

**风险与工作量**：纯控制流，**无前缀缓存影响、无配对风险**。约 6–10 行，是全表比值最高的一条。

### 3 · 打通 raw_logs / 归档的检索通道，替代「挂截断器 + 抽取器」

**问题**：被宿主丢弃的原文在插件库里躺得好好的，但模型没有任何一条路径能查到它。

**证据**：`on_llm_response:674–676` 全量写 `raw_logs`；`storage.py:177–226` 归档 zip；`storage.py:415–446` `search_archives`；调用点仅 `page_api.py:147`；`cyrene_search`（`main.py:1229–1270`）只调 `_recall_l1/_recall_l2`。

**改法**：`storage.py` 新增 `search_raw_logs(user_id, keyword, limit)`（`SELECT role, content, created_at FROM raw_logs WHERE user_id=? AND content LIKE ? ORDER BY created_at DESC LIMIT ?`，注意 `storage.py:240` 的 TTL 条件在此不要照抄——归档前的旧流水正是要捞的东西）；`cyrene_search` 的 `scope` 增 `raw`，并在 `all` 分支末尾追加兜底：先 `search_raw_logs`，再 `storage.search_archives(q, limit=5)`，逐字原文作为第三段返回并打 `[原文/时间]` 标记。`:1270` 的 1600 字总截断要给原文留额度（或按段配额截断）。05 问题 5 的答案是**不要抽取器**：逐字原文 + 按需回查比正则抽取更保真，且仍为零模型调用。

**风险与工作量**：不碰宿主截断器、不动 `req.messages`，**无配对风险**；结果只经工具返回，不进 prompt 前缀，**无缓存影响**。风险是旧原文被模型误当当前事实，必须带时间标记；归档 zip 逐行扫在高 `limit` 下有 I/O 成本，建议加 `files` 上限。约 25–35 行。

### 4 · 固定段与浮动段彻底隔离，各用独立预算

**问题**：浮动段排在固定段之前并共享同一预算池，导致固定段的截断位置每轮漂移，共同前缀被压短。

**证据**：`main.py:449–459`（`take` 读写同一个 `remaining[0]`）、`:465–480`（任务 + 关系在固定段之前）、`:476–480`（`get_relationship` 的 `recent_mood` 会被 `main.py:922` 每轮改写）、`:502–515`（L0 固定排序但受 `take(0.38)` 截断）、`:566–581`（余量回收又追加一段）、`:588–589`（硬截断 + 追加「已截断」）。

**改法**：`_build_memory_block(user_id, query)` 拆成 `_build_static_part()` 与 `_build_dynamic_part()`。静态段 = `header` + identity（`:487–498`）+ L0 固定排序段（`:500–515`）+ 常量指针，**单独一个常量预算、不读 `remaining[0]`**，按整行边界截断，结果按内容哈希缓存（哈希不变则直接复用字符串）；动态段 = 任务黑板、关系状态、L1、L2、LivingMemory、余量回收，一律追加在静态段之后，用另一份预算。`take()` 参数化为 `take(lines, share, pool)`，两池互不扣减。删除 `:588–589` 的硬截断，改为静态段超限时按整行丢弃（尾部 `【记忆上下文结束】` 必须恒定）。`on_llm_request:63` 组装改成 `static + dynamic + "\n\n" + req.prompt`。**关系状态必须移进动态段**——它每轮可能变。

**风险与工作量**：这是唯一直接动前缀的改动，**无配对风险**（不碰 `req.messages`）；缓存影响是正向的，但上线必须按 04 第六节用 `/cyrene_inject_preview` 连跑两轮比对**最长公共前缀长度**，而不是总字符数；固定段内容真变了（新增 L0）会主动 `cache_write` 一次，符合 00 横评第 23 行「单调」要求。约 40–60 行。

### 5 · 删除主表记录时同步清理 embeddings

**问题**：归档和各类删除只删主表，孤儿向量继续参与全表相似度计算，挤占候选名额甚至把真实条目挤出 top。

**证据**：删除点 `main.py:1163`（归档 DELETE）、`main.py:1371`、`storage.py:478–492`、`page_api.py:173 / 197 / 208`，全部只删主表；`get_all_embeddings`（`storage.py:407–411`）无条件返回全表；`_recall_l1:297–305` 用这些 id 算分并取 `[:top+6]`，随后 `:316–320` 才拿 id 回查 `l1_working`——幽灵 id 查不到行，却已占掉候选位。

**改法**：`storage.py` 新增 `delete_embeddings(ids: list, record_type: str)`，在上述每个 DELETE 的同一事务里调用；`page_api.move_l0`（`:160–179`）把 L0 移到 L1/L2 时也要删 `record_type='l0'` 的旧向量。另写一次性 `purge_orphan_embeddings.py`：`DELETE FROM embeddings WHERE record_type='l1' AND record_id NOT IN (SELECT id FROM l1_working)`，l0/l2 同理。顺带给 `embeddings` 加 `record_type` 单列索引——`storage.py:104` 已有的 `idx_emb_record(record_id, record_type)` 是 `record_id` 在前，无法为 `WHERE record_type = ?` 提供前缀，`get_all_embeddings`（`storage.py:410`）每轮全表拉 BLOB，319 条量级尚可，长了会痛。

**风险与工作量**：纯存储层，**零缓存 / 零配对影响**；一次性脚本建议先 `SELECT COUNT(*)` 看孤儿量再删。约 15–25 行 + 一个脚本。

### 6 · `_current_query` 改显式传参

**问题**：当前轮 query 挂在插件实例上，并发请求会串台，A 的召回词被 B 覆盖。

**证据**：`main.py:32` 定义、`:55` 赋值、`:520` 与 `:534` 读取；`:693` 调试命令也赋值同一实例变量。

**改法**：`_build_memory_block(self, user_id, query: str)`，`on_llm_request:55–56` 与 `cyrene_inject_preview:693–694` 直接把 query 传进去，删除 `self._current_query`。与建议 4 的函数签名改动合并做，一次改完。

**风险与工作量**：**无缓存 / 无配对影响**。约 5 行。

### 7 · 修复面板链路的三处断线

**问题**：页面 API 注册完立刻被置空，且面板依赖的模型方法根本不存在，WebUI 三个功能全断。

**证据**：`main.py:36–38` 注册 `self.page_api`，`main.py:42` 无条件 `self.page_api = None` 覆盖；`main.py:773` 因此永远判定「未注册」；`page_api.py:130`、`:153` 调 `self.plugin._get_llm_response`，全项目 grep 无定义；`main.py:41` 的 `self._current_query = ""` 缩进错在 `except` 内。

**改法**：删掉 `main.py:42`，把 `:41` 移出 except（配合建议 6 一并删）；在 main.py 补一个 `_get_llm_response(prompt)`：`p = self.context.get_using_provider()`，`resp = await p.text_chat(prompt=prompt)`，返回 `resp.completion_text`，供 `page_api.py:130 / 153` 直接调用。改完按 04 第六节**必须看日志**确认 `[Cyrene Memory] 官方页面 API 已注册` 与工具注册数量，不能只信重载返回 success。

**风险与工作量**：**无缓存 / 无配对影响**；面板精简/重总结会写 L0（`page_api.py:133`、`:154`），间接改变固定段，属一次性 `cache_write`。约 10–20 行。

### 8 · 统一配置口径，补上 `inject_l1`，解开注入与写入的耦合

**问题**：三个默认值各说各话，一个配置项从未被读取，而关掉注入会连记忆写入一起停掉。

**证据**：`main.py:29`（1200）vs `_conf_schema.json:63`（1500）vs 01/04（3500）；`main.py:518` `getattr(self, 'inject_l1', True)` 但 `_conf_schema.json` 无此项、`__init__` 也未读取；`main.py:681` 与 schema:79 默认 15 vs 01 的 10；`on_llm_response:647` 用 `self.inject_enabled` 门控**写入**。

**改法**：`__init__` 补 `self.inject_l1 = inj.get("inject_l1", True)`，schema 的 `memory_injection.items` 补同名 bool 项；`on_llm_response:647` 改用 `self.config.get("reflection", {}).get("enabled", True)` 控制写入，把「是否注入」与「是否记录」解耦；把 `max_chars` 的 schema 默认对齐实测值（**值本身需实测确认**），并在 01/04 里标注来源。

**风险与工作量**：改 `max_chars` 默认值会改变注入长度，一次性破坏前缀，选维护窗口做；**无配对风险**。约 8–15 行。

### 9 · L1 只补两个真缺的出口，顺手修归档 SQL 的跨用户边界

**问题**：已有的渐淡 / 归档 / 降级三条出口之外，只缺「用得多且稳定的事实升回 L0」；同时归档 SQL 会跨用户误删。

**证据**：写入与出口见错判 B；`main.py:1140–1144` 的归档 SQL **外层与子查询都没有 `user_id` 条件**，子查询 `ORDER BY updated_at DESC LIMIT 50` 是全局最近 50 条；`l1_working.updated_at` 在 `storage.py:44` 无 `NOT NULL`，为 NULL 的行 `updated_at < cutoff` 恒假，永不归档；`main.py:743` 的 `[L0降级]` 前缀在 `:340` 有专门排序处理。

**改法**：新增 `_promote_l1(user_id)`，在 `_run_reflection:1131` 归档之前调用：`SELECT * FROM l1_working WHERE user_id=? AND use_count >= 5 AND last_used_at > now-14d AND key NOT LIKE '[L0降级]%'`，逐条过 `main.py:732` 的 `LIMITS` 守卫，通过者 `upsert_l0(category='environment' | 'preference', ...)` → `delete_l1_working` → `delete_embeddings`（建议 5）三步同事务；被拒的保持不动。沉淀 `MEMORY_CONSTANTS.md` **不做自动化**：常量一旦进固定段，每次手工改动都会打断前缀，维护成本转嫁到缓存上，不划算，交给 `cyrene_get` 按需取即可。归档 SQL 补 `WHERE user_id=?` 与子查询的 `WHERE user_id=?`，并把条件改为 `COALESCE(updated_at, 0) < ?`。`use_count` 高但 `value` 是临时状态的条目由 `[L0降级]` 前缀和 14 天新鲜度共同挡住，不会赖着晋升。

**风险与工作量**：晋升会改固定段内容，只在晋升发生那一轮打断一次前缀；按 00 横评第 23 行，条目一旦晋升**不因老化回退**（单调）。**无配对风险**。约 40–60 行。

### 10 · 把验证指标从「字符数波动」换成「最长公共前缀」，并补配对安全回归测试

**问题**：现有验收口径测不到缓存是否真的命中，且 00 横评点名的配对安全切点没有任何测试兜底。

**证据**：01 用「逐轮字符数波动 572」判定缓存失效；`main.py:588–589` 硬截断会追加尾巴；`00_起点_压缩横评.md:19` 要求「配对安全切点应优先确认并加单测」；包内只有 `test_reader.py`（16 行，测兼容层），无前缀 / 配对测试。

**改法**：新增 `@filter.command("cyrene_inject_diff")`：连续生成两轮 block，打印 `最长公共前缀长度`、首个差异偏移、静态段哈希，用不同 query 连测 10 轮断言静态段哈希恒定（现有 `/cyrene_inject_preview` 保持不动，只做对照）。新增 `test_prefix_stability.py`（构造固定 L0 + 变化的 query / 任务 / 关系，断言 `static_part` 逐字不变）与 `test_pairing_safety.py`（构造含 `tool_calls` 与 `tool` 结果的 `req.messages`，断言任何切分函数都不会把切点落在两者之间）。真正的收益指标是 provider 返回的 `prompt_cache_hit_tokens`，包内无日志，**需实测确认**，用 `/cyrene_inject_diff` 只能做前置自检。

**风险与工作量**：纯调试与测试代码，零运行影响；**无前缀 / 配对风险**。约 30–40 行。

---

## 二 · 实施顺序

```
第 1 批（无依赖，十分钟级）：2 → 6 → 7 → 8 → 5
第 2 批（先隔离再动召回）：4 → 1 → 10（用 diff 验 4 的效果）
第 3 批（独立）：3 → 9
```

第 4 条必须先于第 1 条：关键词命中置顶会让浮动段内容变化，若两段尚未隔离，收益会被前缀抖动抵消。第 10 条的 diff 命令应在第 4 条之前先落地，否则改动前后没有可比基线。

---

## 三 · 05_待决问题.md 的八个方向（结论 + 落地位置）

| # | 结论 | 理由 / 落地位置 |
| :--- | :--- | :--- |
| 1 | 不切「L0 全量常驻」，切「静态 / 动态」；L0 也不是全量 | `main.py:512–515` 已按 0.38 预算截断并丢弃溢出条目。静态段只放 header + identity + L0 固定排序段，用独立预算；无关 L0 常驻会稀释注意力，但换来的前缀稳定更值钱。`_build_memory_block` |
| 2 | **不做 FTS5**，改中文 bigram + 反向子串匹配 | 现有层是 `LIKE`，不经过分词器，unicode61/trigram 之争是伪问题；带符号专名由 `[a-zA-Z0-9_\-]{2,}` 整枚保留即可。`_extract_tokens`（`main.py:100`） |
| 3 | 关键词命中**直出置顶**，不用 RRF / 加权归一；条数由动态段配额决定 | 两路分数不可比但不需要可比；置顶 1–3 条，3500 字符预算只约束动态段，静态段独立。`_recall_l2:262–264`、`_recall_l1:340` |
| 4 | **不挂宿主截断器，不建影子副本**——副本已有，接检索即可 | `raw_logs` + `_archive_l1_batch` + `search_archives` 三段齐全；挂宿主钩子的失败模式（版本耦合、切点丢失）全部规避。`cyrene_search`（`main.py:1229`） |
| 5 | 不做抽取器、不上小模型；逐字原文 + 按需回查 | 抽取必然丢信息，而原文已在库里；「零模型调用」的初衷由「检索而非生成」满足。`storage.search_raw_logs` + `search_archives` |
| 6 | 上限沿用现有「7 天 + 最近 50 条」；只补晋升 L0，不做常量沉淀自动化 | `use_count`/`last_used_at` 已在写，判据用 `use_count>=5 且 14 天内用过 且 非 [L0降级] 且 过 LIMITS`；高 use_count 的临时状态由前缀与新鲜度双门槛挡住。`_promote_l1`、`_run_reflection:1140` |
| 7 | 信号判定交给**规则**，不交给模型；即时写只做「用户明确纠正 / 路径变更」两类 | 规则可撤销、可审计、零模型调用；误写用 `old_key` 融合（`main.py:1371`）撤销，或 `cyrene_l1_clear` 兜底。批量反思仍是主路径，不建议全面事件化——每轮一次 LLM 判断的成本高于收益 |
| 8 | 明确划界 + 检索结果去重，不合并存储 | L1 只放「当前在做的状态」、L2 只放「已经发生且关于人的事」（`_run_reflection:970–995` 已是这个取向）；`cyrene_search:1251–1262` 返回前按 `content` 归一化去重即可，不动表结构 |

---

## 四 · 明确不建议做的事

- **新建 FTS5 虚拟表 / trigram 索引**：现有 `LIKE` 层已能子串命中，问题是短路分支不是索引；建索引要处理写入同步、中文分词、迁移，收益为零。
- **挂 AstrBot 截断器或自建压缩/抽取器**：影子副本与逐字检索通道已具备，且硬约束四规定插件不做压缩。
- **重写 `_rank_l0` 或恢复「L0 按相关度浮现」**：它是死代码，恢复会直接毁掉前缀稳定性（00 横评第 23 行）。
- **全面事件级反思**：每轮一次模型判断换来的信息增量，配不上成本与污染风险；只做两类规则化即时写。
- **改 `req.contexts` / 在工具循环内注入 / 按项目分表**：任务书第五节已定，不再重复。

---

## 五 · 需实测确认清单（包内无数据，不做臆测）

1. 运行配置里 `memory_injection.max_chars` 与 `reflection.trigger_count` 的真实值，以及它们与 `_conf_schema.json` 默认值的关系。
2. 人设 `cyrene_private` 的 tools 白名单是否包含 `cyrene_get` / `cyrene_search` / `cyrene_update_working_memory`（硬约束一）；若缺，建议 3 的检索通道对模型仍不可达。
3. `on_llm_request` 在工具循环内是否每轮只触发一次；若重复触发，`main.py:63` 存在记忆块反复叠加进 `req.prompt` 的风险，需在 `on_llm_request` 加幂等标记。
4. provider 返回的 `prompt_cache_hit_tokens` / `cache_write_tokens` 实测值——这是判断建议 4 是否真的生效的唯一硬指标。
5. `embeddings` 表里孤儿向量的实际条数、L0/L1/L2 的真实条数与 `updated_at IS NULL` 的行数。
6. 每次改动后按 04 第六节核日志：重载 success ≠ 生效；注入效果用 `/cyrene_inject_preview`（及新增 `/cyrene_inject_diff`）直接看拼出来的块。
