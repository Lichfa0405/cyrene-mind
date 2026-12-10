# 建议 —— cyrene-memory 外部架构评审

> 依据 02_外部评审任务书 产出。已通读 00/01/03/04/05 与 cyrene-memory/ 全部源码快照（main.py 1389 行、storage.py 492 行、embedding_engine.py、_conf_schema.json）。下文行号均对应包内快照。
> 共 7 条建议，按「收益 / 成本」降序。每条固定四段：问题 / 证据 / 改法 / 风险与工作量。

---

## 〇 · 先纠错：01 里有两处判断已经过时

任务书说这一节比新建议更值钱，所以放在最前面。

**纠错一 · 差距一的框定错了：被丢的对话原文并没有消失，真正蒸发的是「硬事实」。**
插件在 `on_llm_response` 里已经把每轮 user + assistant 原文写进 raw_logs（main.py:673-676），反思器读的也是 raw_logs 而不是宿主上下文（storage.py:331-340）。宿主丢 25 轮丢的是它自己的 contexts，插件侧的原始流水一直在（TTL 7 天）。硬事实蒸发的真实原因是：反思 prompt 明确禁止把「系统参数、阈值、端口、版本号、路径」写入 L0（main.py:958-963），而除反思器外没有任何机制承接这类信息。
**推论：05-Q4 的解法随之改变。** 不需要去找 AstrBot 截断器的钩子（有没有都不重要），也不建议做影子对话副本——影子副本的失败模式太多：漏轮即产生空洞、插件重启后追不齐、宿主 LLM 压缩与截断丢弃无法区分、快照本身吃内存。正确挂点是 `on_llm_response`：数据已经到手，只缺一层抽取。见建议四。

**纠错二 · 差距四的「use_count / last_used_at 代码里无人写入」已不成立。**
当前快照里召回即回写：L1 在 main.py:344-352、L2 在 main.py:266-274，`merge_l2_duplicate` 也累加 use_count（storage.py:276-282）。P3 渐淡重排（`_freshness`，main.py:116-130）已经在用这两个字段。差距四真正缺的只剩三个出口（晋升 / 降级 / 沉淀），工作量比 01 估计的小。见建议六。

另附两处小口径偏差（不影响结论）：01 说反思「每 10 条触发」，代码与 _conf_schema.json 默认均为 15（main.py:681、schema reflection.trigger_count），运行时配置若为 10 需实测确认；04 说注入上限 3500，schema 默认 1500、代码兜底 1200（main.py:29），3500 应是运行时配置值，同样需实测确认。

---

## 建议一 · 免费修复包：五个一处行的正确性问题

**问题**：面板 API 注册后被立即清空；L1 注入开关没接配置；跨用户并发时召回用错 query；死代码误导后续维护；并发读写无锁保护。

**证据**：
- main.py:42 —— `self.page_api = None` 与 `if` 同级，在 33-41 行注册成功之后无条件把引用抹掉，导致 `cyrene_webui`（main.py:773）永远报「页面 API 未注册」；
- main.py:518 —— `getattr(self, 'inject_l1', True)`，但 `__init__` 只设置了 inject_l0 / inject_l2 / inject_lm（main.py:26-28），`_conf_schema.json` 也没有 inject_l1 项，配置永远关不掉 L1 注入；
- main.py:55 —— `self._current_query` 是实例级共享变量，`_build_memory_block` 内有 await（向量召回），两个用户并发时 A 的召回可能用上 B 刚写入的 query；
- main.py:132-181 —— `_rank_l0` 定义后无任何调用点（.bak 文件里才在用），是 P1 改固定序后遗留的死代码；
- storage.py:120-123 —— `_conn()` 无 busy_timeout、无 WAL；反思是 `asyncio.create_task` 后台写（main.py:685），注入路径同时开独立连接读（main.py:211、310），偶发 `database is locked` 的温床。

**改法**：
1. 删除 main.py:42 这一行；
2. `__init__` 加 `self.inject_l1 = inj.get("inject_l1", True)`，schema 的 memory_injection.items 里补 inject_l1 项；
3. `_build_memory_block(user_id, query)` 增加 query 形参，`on_llm_request` 与 `cyrene_inject_preview` 各自把本地 query 传进去，删除 `self._current_query` 实例变量；
4. 删除 `_rank_l0` 整段（若舍不得就注释标明「停用原因：破坏前缀稳定」）；
5. `_conn()` 里加 `conn.execute("PRAGMA busy_timeout=5000")`，并在 `_init_db` 一次性执行 `PRAGMA journal_mode=WAL`。

**风险与工作量**：不碰注入内容，不影响前缀缓存，无配对风险。约 20 行改动，全部可独立验证（重载后看日志 + `/cyrene_webui` 回显）。

---

## 建议二 · P0 前缀拆分：固定段贴 prompt 头，浮动段挂 prompt 尾

**问题**：按相关度召回的 L1/L2 夹在注入块中部，任何一轮召回变化都使变化点之后的全部内容（包括 system prompt）移出缓存前缀，这就是逐轮 572 字符波动的来源。

**证据**：main.py:62-63 整块前插；`_build_memory_block`（main.py:431-591）的 parts 顺序为 任务→关系→identity→L0浮动→L1召回→L2召回→LivingMemory→余量回收，其中 L1（main.py:518-529）与 L2（main.py:533-549）两段完全由当轮 query 决定。

**改法**：
1. 把 `_build_memory_block` 拆成两个函数：
   - `_build_fixed_block(user_id)`：header 规则文案 + 任务黑板 + 关系状态 + identity + L0 浮动（保持 main.py:504-508 的固定序排序，**不要**引入相关度排序）+ LivingMemory top5（read_memories 不带 keyword，结果只随库变，属准固定）+ 余量回收。预算约占总上限 60%；
   - `_build_floating_block(user_id, query)`：仅 L1 召回 + L2 相关事件，预算占 40%，内部沿用现有 `take()` 比例分配；
2. `on_llm_request` 改为：`req.prompt = fixed + "\n\n" + req.prompt`，随后 `if floating: req.prompt = req.prompt + "\n\n" + floating`；
3. 固定段内所有排序必须确定性：L0 已按 (category, key) 排序没问题；`get_active_tasks` 目前按 updated_at DESC（storage.py:377），建议改为 (status, title) 二次排序，避免「只更新了 summary 就换序」造成无内容变化的前缀失效；
4. 验证沿用 04 的血泪流程：改后 `/cyrene_inject_preview` 连看三轮，固定段逐字节一致才算过；再看 provider 侧 cache hit 指标。

**风险与工作量**：只改 req.prompt，不碰 req.contexts / req.messages，无配对风险。固定段从此稳定命中前缀缓存；浮动段挂在 system prompt 尾部，每轮变化只失效尾部后缀，缓存收益最大化。L0 37 条全量常驻是值得的：约一千余字符的成本换来的是「不依赖召回的完整性」，header 里已有「不相关就忽略」的声明兜底注意力问题，不要为省这几百字引入逐轮重排——那正是波动的源头（回答 05-Q1）。约 80 行。

---

## 建议三 · P0 关键词层：不是缺索引，是两条腿被写成了串行

**问题**：`_recall_l1` / `_recall_l2` 的关键词逻辑只在向量**空手而归**时才启动；向量只要返回了东西——哪怕语义跑偏——关键词层就整轮缺席。「机械硬盘归档路径」召回偏好条目而非那条常量，根因在此，不在向量模型本身。

**证据**：main.py:216-221（`if vec_hits: rows = ...`，`if not rows:` 才进关键词三级回退）；main.py:314-321（L1 同款结构，`if not rows and tokens:`）。

**改法**：
1. 两个函数都改成「两路并行」：向量路照旧；关键词路无条件执行，直接复用现成的 Level1/2 三级 LIKE 逻辑（main.py:222-256）和 `_extract_tokens`（main.py:100-114），无需新建索引；
2. 合并规则（回答 05-Q3）：不做归一化加权——余弦与 BM25 尺度不可比，加权系数永远在漂移。采用：**子串精确命中直接置顶**（常量召回是二值问题：路径要么命中要么没命中，不参与排序）；其余两路结果按 RRF 融合（`score = Σ 1/(60+rank)`）去重合并；
3. 置顶判定：token 含 `/`、`\`、`:`、`.` 或纯数字端口形态，且在 content/key/value 中做 `in` 命中，即视为专名精确命中；
4. 命中条数与预算协调：合并去重后仍按现有口径截取——L1 最多 top2、L2 最多 top3 进浮动段，字符预算由建议二的浮动段 `take()` 统一管。

**风险与工作量**：纯读路径改动，无前缀/配对风险；唯一注意点是 `_recall_l1` 被 `cyrene_search` 复用（main.py:1254），改完连工具路径一起测。关于 05-Q2 的 FTS5 选型：**当前 319 条的规模先不建 FTS5**，LIKE 全表扫描在百行级是微秒开销，建索引反而引入同步维护成本；若将来条目过万再上 FTS5 trigram——中文需要字级 n-gram，trigram 的子串语义与专名匹配天然契合，`/` `.` `:` 等符号不会被切碎，≥3 字符的专名均可命中，不足 3 字符的 token 退回 LIKE（SQLite 需 ≥3.34，Python 3.12 自带版本一般满足，需实测确认）。约 60 行。

---

## 建议四 · P1 确定性抽取：在 on_llm_response 就地拦下硬事实

**问题**：路径、端口、报错码、用户明确指令这类硬信息，反思器被 prompt 明令禁收（main.py:958-963），又没有别的承接者——这正是差距一与差距五的共同病根。一条机制同时治两个差距。

**证据**：main.py:958-963（反思禁令）；main.py:673-676（原文已在手）；01 差距一/五；05-Q4/Q5/Q7。

**改法**：
1. 新增 `_extract_hard_facts(text) -> list[(类别, 片段)]`，纯正则、零模型调用：
   - 路径：`(?:/[\w.\-]+){2,}` 与 Windows 盘符形态；
   - IP/端口：`\b\d{1,3}(?:\.\d{1,3}){3}(?::\d{1,5})?\b`；
   - URL：`https?://\S+`；
   - 报错：`(Error|Exception|Traceback|errno|错误码|0x[0-9a-fA-F]{4,})` 及其后 120 字符上下文；
   - 明确指令：`(记住|以后|今后|别再|不要再|必须|一律|总是)` 起、截后续 50 字符；
2. 在 `on_llm_response` 的 raw_logs 写入之后调用，对 user_text 与 assistant_text 各跑一遍；每轮最多落 3 条，防刷屏；
3. 落点：`upsert_l1_working(user_id, f"[自动]{类别}:{锚点词}", 片段)` + `_spawn_l1_embed`。key 带 `[自动]` 前缀——误写时模型可用现成的 old_key 机制覆盖（main.py:1368-1372），人工可用 `/cyrene_l1_clear` 清，且建议六的衰减会把没人用的自动条目 30 天后自动降级，自清洁；
4. 命令类（docker/systemctl/git 等）只从反引号或代码块内提取，裸文本不提取，压误报；
5. **凭据 / API Key / 密码禁止自动抽取**——安全红线，维持手动记录（01 里「面板凭据手动记」的做法保留）。

**风险与工作量**：不碰注入路径，无前缀/配对风险。主要风险是误报污染 L1，已用 `[自动]` 前缀 + 每轮限额 + 30 天自降级三重兜底。不引入小模型：硬事实结构简单，正则召回率足够，语义层判断已有反思器和六个工具覆盖（回答 05-Q5/Q7）。可选二期：在 on_llm_request 只读扫 req.contexts 增量补抓工具输出里的报错（只读不违反硬约束四），但需按内容哈希去重以对抗宿主压缩重写，一期不做。约 70 行。

---

## 建议五 · 注入路径性能：query 向量每轮算了两遍，且超时 120 秒压在热路径上

**问题**：每个请求在注入阶段对同一个 query 做两次远程向量化（`_recall_l1` 与 `_recall_l2` 各一次），且 `get_embedding` 的超时是 120 秒——Ollama 一旦卡住，用户发消息后要等几分钟才等到回复，且 `_ollama_lock` 串行化会让等待叠加。

**证据**：main.py:295 与 main.py:193 两次 `get_embedding(query)`；embedding_engine.py:16（timeout 默认 120）、:8（Semaphore(1)）、:29-32（wait_for timeout+5）。

**改法**：
1. `_build_memory_block` 开头统一算一次 `q_vec = await self.embedder.get_embedding(query)`，作为参数传入 `_recall_l1` / `_recall_l2`（与建议一的 query 形参改造顺手一起做）；
2. 给注入路径的向量化加快速超时：`get_embedding(text, timeout=None)` 增加可选参数，注入侧传 3 秒；超时或返回空则两路召回自动退化为纯关键词（建议三改完后关键词路本就在，退化是自然的）；
3. 反思与写后补向量路径保持原超时不动（后台任务，慢无所谓）。

**风险与工作量**：纯性能与可靠性改善，注入内容不变，无前缀/配对风险。退化路径要用「停掉 Ollama 再发消息」实测一次。约 30 行。

---

## 建议六 · P2 L1 三个出口：晋升 / 降级 / 沉淀，挂在反思后的维护段

**问题**：L1 只有「7 天未更新且跌出最近 50 条 → 打包删除」一个出口（main.py:1131-1169），高价值条目和垃圾条目同归于尽；晋升 L0、降级 L2 两个出口缺失。

**证据**：main.py:1139-1165（现有归档逻辑）；use_count / last_used_at 已有写入点（见纠错二），判据数据是现成的。

**改法**：
1. 把 main.py:1131-1169 的归档段抽成 `_l1_maintenance(user_id)`，仍在每次反思完成后调用，按序执行：
   - **晋升**：`use_count >= 5` 且 `updated_at` 距今 > 14 天（经得起时间检验）且 value 通过 LIMITS 字数守卫（复用 main.py:732 那套）→ `upsert_l0` 写入，类别默认 environment（L0 environment 的定位就是「工程基建字典」，见 main.py:709，常量沉淀不必另起 MEMORY_CONSTANTS.md 第四存储，数据库内闭环），随后删 L1 原条目；
   - **降级**：距今 > 30 天且 `use_count <= 1` → `append_l2(content=f"{key}: {value}", importance=0.3)`，删 L1 原条目，走 `_spawn_l2_embed` 补向量；
   - **归档**：保留现有逻辑兜底；
2. 容量上限维持现状的事实值 50 条（现有归档已按此切），不必新增参数（回答 05-Q6）；
3. 权重组合原则：晋升要求「用得多 **且** 放得久」双条件，防「高频低价值」条目赖着不走；降级只看「没人用且老」。不要造更复杂的综合评分；
4. 顺带做召回去重（回答 05-Q8）：注入时选中的 L1（≤2 条）× L2（≤3 条）两两算一次余弦（最多 6 对，向量都是现成 BLOB），相似度 > 0.9 去掉较旧的一条。L1/L2 的边界用划界而非合并去重解决：L1 只放「当前在做」（可变状态），L2 只放「已经发生」（不可变事件），本维护段的降级逻辑就是边界的自动执行器。

**风险与工作量**：维护段在后台反思任务内执行，不在注入热路径，无前缀/配对风险。晋升误判会把低价值条目抬进常驻区——用「双条件 + LIMITS 守卫 + 可被 cyrene_update_profile 同 key 覆盖」兜底。约 90 行。

---

## 建议七 · 反思加时间兜底触发：安静期的对话正在静默蒸发

**问题**：反思只有条数触发（≥ trigger_count 才跑）。用户若只聊了五六轮就安静超过 7 天，这批 raw_logs 到 TTL 也不会达到触发数，永远不被反思；且过期行没有清理逻辑，只在表里堆积。

**证据**：main.py:679-685（仅条数判断）；storage.py:160（ttl_days=7.0）；storage.py:177-226（归档只切 is_reflected=1 或 30 天宽限，过期未反思行无 DELETE）。

**改法**：
1. `on_llm_response` 的触发判断改为「条数达标 **或** 最早一条未反思记录距今 > 48 小时」；
2. `_init_db` 或维护段里加一条周期清理：`DELETE FROM raw_logs WHERE expires_at < ? AND is_reflected = 1`（未反思的过期行先由时间触发抢救，抢救完再清）。

**风险与工作量**：时间触发会让小批量反思变频繁，反思模型是 flash 级且有空数组默认，成本可忽略；无前缀/配对风险。约 10 行。

---

## 附 · 05 八个待决问题速查

| # | 结论 | 详见 |
|---|------|------|
| Q1 前缀怎么切 | 固定段（规则头+任务+关系+identity+L0全量固定序+LM top5）贴 prompt 头；浮动段（L1+L2 召回）挂 prompt 尾。L0 37 条全量常驻值得，不引入逐轮重排 | 建议二 |
| Q2 中文 FTS | 319 条规模先不建 FTS5，LIKE 足够；过万再上 trigram（子串语义契合专名、符号不切碎、<3 字符退 LIKE）；SQLite ≥3.34 需实测确认 | 建议三 |
| Q3 两路合并 | 子串精确命中置顶 + 其余 RRF（k=60），不做归一化加权 | 建议三 |
| Q4 抽取挂哪 | 不挂截断器、不做影子副本（失败模式：漏轮空洞/重启追不齐/压缩与丢弃不可分/快照膨胀）；挂 on_llm_response，raw_logs 已是全量流水 | 纠错一、建议四 |
| Q5 抽什么 | 路径/IP端口/URL/报错/明确指令五类，纯正则足够；命令仅从代码标记内提取；凭据禁止自动抽取；不引入小模型 | 建议四 |
| Q6 L1 容量与出口 | 上限维持事实值 50；晋升=use_count≥5 且 >14 天且过字数守卫；降级=>30 天且 use_count≤1；「用得多且放得久」双条件防赖着不走 | 建议六 |
| Q7 事件级防污染 | 信号判定用规则不用模型；`[自动]` 前缀 + 每轮限 3 条 + old_key 覆盖 + 30 天自降级；决策类不自动写（模型已有工具路径） | 建议四 |
| Q8 L1/L2 边界 | 划界不合并：L1「当前在做」/L2「已经发生」，维护段自动执行边界；注入时选中条目跨层 >0.9 去重 | 建议六 |

## 附 · 落地顺序建议

1. 建议一（免费修复包）→ 2. 建议二（前缀拆分，当轮即生效可验）→ 3. 建议三（关键词并行，用「机械硬盘归档路径」回归）→ 4. 建议五（性能，与二三顺手）→ 5. 建议四（硬事实抽取）→ 6. 建议七（时间触发）→ 7. 建议六（L1 出口，观察两周 use_count 数据后再调阈值）。
每步都按 04 的验证纪律：rsync → 面板重载 → 看日志确认真的生效 → `/cyrene_inject_preview` 核对注入块。
