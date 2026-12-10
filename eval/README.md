# S3-21 记忆评测 harness

> 分支：`s3/21-eval-harness`　基准：`b1e804f`
> 本目录只测量 Core，不被生产代码导入；评测期间不改 `src/**`。

## 1 · 这是什么

S3-20 把「写入 → 召回 → 注入」接通后，第一次可以用同一份题库、同一组配置
横向比较记忆召回质量。本 harness 提供：

- 100 道冻结的**合成**题（不读取任何真实对话），五个切片各 20 题；
- 四个 baseline 对照：`legacy` / `pipeline` / `no_gate` / `no_rank`；
- 六个指标 + 延迟分位数，全部是纯函数并带手算校验；
- 一份 `generate_from_db.py`，供用户在宿主上对自己库的副本生成脱敏题库。

## 2 · 怎么跑

```bash
pip install -e ".[dev]"
pytest -q -rs                      # 0 skipped
ruff check .
mypy src eval
python -m eval.runner --baselines all
```

runner 默认读取 `eval/data/queries.jsonl` 与 `eval/data/evidence.jsonl`，把
`results.json`（机器可读）和 `results.md`（人读）写到 `eval/results/`，同时把
Markdown 打到 stdout。

常用参数：`--baselines legacy,pipeline`、`--k 10`、`--limit 50`、
`--queries ...`、`--evidence ...`、`--out-dir ...`。

### 参考结果（本机一次运行）

| baseline | recall@5 | MRR | evidence_coverage | false_memory_rate | 平均注入字符 | 预算触顶率 |
|---|---|---|---|---|---|---|
| legacy | 1.000 | 0.915 | 1.000 | 11.5% | 325.4 | 0% |
| pipeline | 0.750 | 0.743 | 0.850 | 0.0% | 201.8 | 60% |
| no_gate | 0.750 | 0.743 | 0.850 | 6.3% | 214.2 | 70% |
| no_rank | 1.000 | 0.931 | 1.000 | 0.0% | 202.4 | 60% |

结论不是「pipeline 全面更好」：出口门把伪造来源降到 0、预算把注入压到上限内，
排序在更新切片上把 MRR 从 0.767 提到 0.925；但它在**时序切片**上被新鲜度带偏，
20 题全部召回了晚期版本。该问题只记录，未在本次任务中修改 Core（见第 7 节）。

## 3 · 数据格式

`queries.jsonl` 一行一题，字段固定：

| 字段 | 类型 | 说明 |
|---|---|---|
| `qid` | string | 唯一 id，`q-001` … `q-100` |
| `slice` | string | `单跳` / `多跳` / `时序` / `更新` / `拒答` |
| `subject_id` | string | 脱敏主体 id，如 `subj-a` |
| `query` | string | 查询文本 |
| `as_of` | ISO 时间 | 评测时把 Clock 钉在此刻；必须带时区 |
| `expected_ids` | [string] | 期望召回的记忆 id；拒答题为空 |
| `expected_refs` | [string] | 期望出现在 `source_refs` 里的来源 id |
| `notes` | string | 为什么这题算对（可为空） |

`evidence.jsonl` 一行对应一题：

| 字段 | 类型 | 说明 |
|---|---|---|
| `qid` | string | 与 queries 一一对应 |
| `memories` | [MemoryRecord] | 该题所在主体的完整语料（含干扰项与无来源项） |
| `expected_ids` / `expected_refs` | [string] | 与 queries 行逐项一致，加载时交叉校验 |
| `notes` | string | 同 queries |

`MemoryRecord` 的 JSON 形态与 `src/cyrene_mind/domain/models.py` 完全一致：
`record_id`、`subject_id`、`kind`、`content`、`created_at`、`source_refs`、
`confidence`、`valid_from` / `valid_to` / `superseded_by`、`metadata`。

未命中的题目会被 `validate_dataset()` 拒绝：缺 evidence 行、期望 id 不在语料中、
两文件期望不一致，都会在算分前报错。

## 4 · 五个切片

- **单跳**：一句话可答的事实（住址、职业、宠物……）。
- **多跳**：需要两条记忆合并（项目成员 + 该成员职责）。
- **时序**：同一事实的早期与晚期版本，问「第一次说是什么时候」，期望早期记录。
- **更新**：事实被覆盖过，期望**最新**记录而不是旧值。
- **拒答**：语料没有该信息，期望 `expected_ids=[]`；正确的产品行为是不编。

拒答题的 recall / MRR / coverage 没有可命中的答案键，汇总时被排除；单独看
`abstain_rate`（返回候选为空的题占比）。Core 目前没有相关性下限，拒答题仍会
返回无关候选，所以 `abstain_rate` 为 0——这是被记录的问题，不是通过标准。

## 5 · 指标

| 指标 | 定义 | 空答案键 |
|---|---|---|
| `recall_at_k` | 前 k 个返回中命中的期望 id 数 / 期望 id 总数 | 0.0 |
| `mrr` | 第一条命中期望 id 的倒数排名 | 0.0 |
| `evidence_coverage` | 期望来源 id 中被返回来源覆盖的比例 | 0.0 |
| `false_memory_rate` | 返回条目里「无 `source_refs` 或没有任何可信来源」的比例 | 0.0（无返回） |
| `injected_chars` | 注入块字符数；有预算时取 `RecallResult.trimmed.text`，无预算时渲染完整块 | — |
| `budget_hit` | 裁剪前文本总长是否超过 `max_chars`（预算触顶） | — |
| `latency_ms` | `perf_counter` 测得的单次 `recall()` 耗时；报告 p50 / p95 | — |

可信来源表在 runner 中取该题语料中所有 `source_refs.source_id` 的并集：用于判断
“伪造/无来源”，而不是判断相关性。相关性由 recall / MRR 负责。

`false_memory_rate` 的分母是返回条目数；一条命中只要有**任意一个**可信来源就不算
伪造，因为多来源记忆仍可追溯。

## 6 · baseline

| 名称 | `PipelineConfig` | 用途 |
|---|---|---|
| `legacy` | 五个开关全关 | S3-20 之前的直进直出：仓库顺序 / 分数排序，无门无预算 |
| `pipeline` | 全开，`max_chars=240` | 抽取 + 去重 + 三路排序 + 出口门 + 预算 |
| `no_gate` | 全开但 `enable_gate=False` | 量化来源门的代价与收益 |
| `no_rank` | 全开但 `enable_ranking=False` | 量化三路打分的价值 |

`240` 是评测专用预算（默认 3500 在合成语料上永远不会触顶），只改 `PipelineConfig`
的参数，不改 Core 默认值。评测用的 repository 返回**全部**候选，不提前按
`limit` 截断——否则排序还没开始，候选就被适配器筛掉了。

## 7 · 从真实库生成题库

```bash
# 先把库复制到临时目录，脚本只读打开，不写、不 VACUUM、不 ANALYZE
cp /path/to/memory.db /tmp/memory-copy.db
python -m eval.generate_from_db \
  --db /tmp/memory-copy.db \
  --out-dir /tmp/eval-generated \
  --sample 100
```

输出 `queries.jsonl` + `evidence.jsonl`，并把生成报告（每个切片实际生成数、缺口、
丢弃行数）打到 stdout。

### 库结构

自动探测同时具备 content 类与 subject 类列的表；可用 `--table` 指定。列名别名：

- 记忆 id：`record_id` / `memory_id` / `mem_id` / `id` / `uuid`
- 主体：`subject_id` / `subject` / `user_id` / `owner_id` / `person_id` / `uid`
- 内容：`content` / `text` / `message` / `value` / `memory` / `summary`
- 时间：`created_at` / `created` / `timestamp` / `ts` / `occurred_at`
- 来源：`source_system` / `source` / `channel` / `platform` 与
  `source_id` / `msg_id` / `message_id` / `event_id` / `ref_id`
- 可选：`kind` 系列、`superseded_by` 系列

缺 `created_at` 时按行号递增合成时间；缺 `source_id` 时用记录 id 合成一条来源。

### 脱敏硬约束

- 手机号、身份证、学号、地址、邮箱、URL 正则替换为
  `<PHONE>` / `<ID>` / `<STUDENT_ID>` / `<ADDRESS>` / `<EMAIL>` / `<URL>`；
- 人名按「姓氏表 + 长度（2–4 字）」识别：`我叫X`、`和X一起`、`X负责`、
  `同事X`、`X的项目` 等姓名槽位先定位候选，再用百家姓（含复姓）校验，
  不依赖姓名黑名单；命中后映射为 `person-1`、`person-2`…，主体 id 映射为
  `subj-a`、`subj-b`…；映射只存在内存，不落盘；
- 地址连同门牌段整体替换：`文三路100号3栋502室` → `<ADDRESS>`，不会只替换
  “文三路”而把 `100号3栋502室` 留在输出里；
- 写文件前做**结构性**自检：除已知模式外，还会重新扫描「像姓名」（姓氏 +
  长度 + 姓名槽位）与「像门牌」（号/栋/幢/单元/室/户/层/楼/院）的残留，
  **命中任何一项就报错且不写文件**；
- 数据库用 `file:...?mode=ro` + `PRAGMA query_only=ON` 打开，测试会校验文件哈希不变。

### 缺口

每个切片的目标数是 `sample // 5`（余数补给前几个切片）。生成不出足够题目时，
`GenerationReport.gaps` 会报告缺口，**不凑数**。例如小库缺少多跳配对时，
`多跳` 的 gap 会大于 0。

## 8 · 已知限制（只记录，不在本任务修 Core）

1. **时序意图没有通道。** 混合排序只有 keyword / freshness / vector 三路；
   “第一次 / 最早”这类意图无法压过“越新越好”，所以 pipeline 在时序切片上
   20 题全部召回晚期版本。这是当前最大的质量缺口。
2. **CJK 关键词按二元组切分。** 查询 `我养什么宠物` 与内容 `我现在养猫` 的
   二元组（`我养` vs `在养`）对不上，导致本应命中的记录靠后；MRR 因此低于 1。
3. **拒答没有相关性下限。** 没有任何候选命中时，service 仍返回按分数/新鲜度
   排序的条目，无法表达“不知道”；`abstain_rate` 恒为 0。
4. **排序对更新切片有效、对时序切片有害。** `no_rank` 在 recall/MRR 上高于
   `pipeline`，说明 freshness 权重在“问最新”和“问最早”之间没有区分能力。
5. **预算 240 是评测参数。** 它让 `budget_hit` 可观测，不代表生产应使用 240。

## 9 · 目录

```
eval/
  __init__.py
  README.md
  schema.py             题目 / 证据 / MemoryRecord 的严格解析与交叉校验
  metrics.py            七个纯函数指标（含延迟分位数）
  baselines.py          四个 baseline + 不截断候选的内存仓储
  runner.py             CLI、评测循环、JSON / Markdown 报告
  generate_from_db.py   只读 SQLite → 脱敏题库
  data/queries.jsonl    100 题冻结题库
  data/evidence.jsonl   题 → 语料 + 答案键
  results/              最近一次运行的 results.json / results.md
```

## 10 · 结构性证据离线对照（SER-1）

`eval/evidence.py` + `eval/evidence_compare.py` 在真实 Core 召回之上做三组同口径
对照：`baseline`、`zero_keyword_empty`、`structural_rule`。它只读离线候选池，
不改生产召回路径。已提交的 `independent_*` 夹具和正式黄金集标签保持原样。

开发调参用中文夹具在：

- `eval/fixtures/calibration_memories.jsonl`
- `eval/fixtures/calibration_cases.json`

夹具刻意把中文正例的实测覆盖率放在 `0.30–0.45`（无 ASCII 专名），并配了同带宽
但缺证据的负例、单条充分证据和同义改写。复跑命令：

```bash
PYTHONPATH=src:. python3 eval/evidence_compare.py \
  --memories eval/fixtures/calibration_memories.jsonl \
  --cases eval/fixtures/calibration_cases.json \
  --suite calibration --subject fixture-subject --k 10
```

报告逐题给出关键词证据条数、最大覆盖、三组命中/判空，并在
`evidence_position` 中记录：

- `pre_gate_sufficient_ids`：`result.ranked.items` 里的充分证据；
- `gated_sufficient_ids` / `final_sufficient_ids`：来源门后与最终返回中的充分证据；
- `preserved_sufficient_ids`：门控前候选与最终返回的交集；
- `status`：`preserved` / `partially_preserved` / `dropped_by_gate` /
  `dropped_in_final_selection` / `no_sufficient_evidence`；
- `expected`：每个期望证据的覆盖、分类（`retained_sufficient` /
  `retained_insufficient` / `gate_dropped` / `final_selection_dropped` /
  `not_retrieved`）和缺失原因。

同一归一化内容去重组的成员 ID 会一起记录；是否丢失按组判定——只要组内任一
记录通过来源门控并最终返回，该充分证据组即记为保留，不会因为代表 ID 先被丢弃
而误报全部丢失。

当前校准结论：默认阈值 `0.50` 下 SER-1 只保住 10 条正例中的 1 条（单条充分
证据），8 条 `0.30–0.45` 正例和 1 条同义改写全部被判空；把阈值降到 `0.33` 时
`n01` 仍误召，升到 `0.34` 又会丢 `c03/c05/c08` 三条正例。部分正负例在覆盖率与
命中条数上完全同构（如 `c03` 与 `n01` 均为 `4/12`），因此本轮不提交新的候选
规则，只归档证据。阈值扫描可复跑：

```bash
for t in 0.30 0.33 0.34 0.40; do
  PYTHONPATH=src:. python3 eval/evidence_compare.py \
    --memories eval/fixtures/calibration_memories.jsonl \
    --cases eval/fixtures/calibration_cases.json \
    --suite calibration --subject fixture-subject --k 10 \
    --coverage-threshold "$t" \
    --json-out "/tmp/evidence_calibration_${t}.json" \
    --jsonl-out "/tmp/evidence_calibration_${t}.jsonl" \
    --markdown-out "/tmp/evidence_calibration_${t}.md"
done
```

## 11 · 离线生成回放与实际回复验收

`eval/generation_replay.py` 用两份锁定夹具跑一遍生成侧：合成记忆语料
（`eval/fixtures/temporal_clarify_cases.json`）→ 临时 SQLite → 真实 Core
`MemoryApplicationService.recall` → `eval.answer_policy.plan_answer` → 规则参考
回复，再逐题核对 `eval/fixtures/generation_blank_cases.json` 里的允许事实、
应引证据与留白条件。

它不读生产库；参考回复只使用策略与命中证据，不是模型文案。检查项同时覆盖策略
（`answer` / `clarify` / `blank`）和实际回复：是否越界引用、澄清是否落单一时间、
留白是否夹带日期/钟点/楼号。默认输出三份文件：

```bash
PYTHONPATH=src:. python3 -m eval.generation_replay
# eval/results/generation_replay.json
# eval/results/generation_replay.jsonl
# eval/results/generation_replay.md
```

用 `--responses` 导入真实模型回复，按 `case_id` 与题集对应；支持 JSON 对象
（`{"g01": "回复"}` 或 `{"responses": {...}}`）和 JSONL
（`{"case_id": "g01", "reply": "回复"}`）。导入必须覆盖全部用例，缺题或题号
越界会直接报错：

```bash
PYTHONPATH=src:. python3 -m eval.generation_replay \
  --responses /tmp/responses.jsonl --require-responses \
  --json-out /tmp/imported.json \
  --jsonl-out /tmp/imported.jsonl \
  --markdown-out /tmp/imported.md
```

验收护栏：加 `--require-responses` 后必须提供 `--responses`，且用例文件状态须为
`locked_contract`；重复 `case_id`、缺题/越界、空回复或单条超 500 字都会失败。
`meta` 会记录 cases / fixture / responses 的 SHA-256，便于回溯这次验收跑的是哪组
输入。退出码 `0` 表示全部契约通过，`1` 表示有失败题，`2` 表示导入或护栏错误。

可用 `--cases` / `--fixture` / `--k` / `--subject` / `--reference-time` 覆盖默认
输入；回复文本只写入结果文件，不写生产库。

