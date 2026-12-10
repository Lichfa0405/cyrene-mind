# 派发单 · S3-21 记忆评测 harness

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`b1e804f`
> 你的分支：`s3/21-eval-harness`　worktree：`../wt-s3-21`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-21 -b s3/21-eval-harness b1e804f
cd ../wt-s3-21
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 时段约定

你是 deepseek flash。工作日 **9:00–12:00、14:00–18:00 是高峰**；重活排 **12:00–14:00、18:00 之后与周末**。
评测 harness 跑起来是批量循环，建议一次性在低谷跑完，别在高峰反复重跑全量。

---

## 1 · 为什么现在做这件事

S3-20 刚把七个模块接上线，Core 第一次有了完整的「写入→召回→注入」路径。
但从头到现在，**没有任何一个数字说明它比旧插件记得更好**。

「记得更好」现在是一句无法证伪的话。这一份就是给它装上尺子。

## 2 · 你要做什么

### 2.1 目录与数据格式

```
eval/
  README.md            说明怎么跑、指标怎么读
  schema.py            题目与结果的数据结构
  metrics.py           指标计算（纯函数）
  runner.py            跑一次评测：对每个 baseline 产出一份结果
  baselines.py         各个 baseline 的定义
  generate_from_db.py  从真实库生成题目（脱敏，供用户在宿主执行）
  data/queries.jsonl   冻结题库（本次随仓库提交，脱敏/合成）
  data/evidence.jsonl  证据表（题 → 期望命中的记忆/来源 id）
```

题目一行一条 JSONL，字段固定：

```
qid           string   唯一 id，如 "q-001"
slice         string   单跳 / 多跳 / 时序 / 更新 / 拒答
subject_id    string   已脱敏的主体标识，如 "subj-a"
query         string   查询文本（脱敏）
as_of         string   ISO 时间，评测时把 Clock 钉在这个时刻
expected_ids  [string] 期望被召回的记忆 id（拒答题为空）
expected_refs [string] 期望出现在 source_refs 里的来源 id
notes         string   为什么这题算对（可选）
```

### 2.2 五个切片，各 20 题，共 100 题

· **单跳**：一句话能答的事实（"我住哪"）
· **多跳**：需要两条记忆合并（"我和谁做的那个项目，他负责什么"）
· **时序**：同一事实早期与晚期版本，问「第一次说是什么时候」
· **更新**：事实被覆盖过，要召回**最新**那条而不是旧的
· **拒答**：库里根本没有的信息，正确行为是**不编**

题库生成规则：
· 你**不能**读真实对话内容。本次随仓库提交的 100 题用**合成数据**（虚构人物、虚构偏好），
  但必须与真实数据结构一致（`MemoryRecord` 字段、kind、source_refs 齐全）
· 另附 `generate_from_db.py`，让用户在宿主上对自己的库跑，产出脱敏题库（见 2.4）

### 2.3 指标（`metrics.py`，纯函数，要有手算校验的测试）

1 `recall_at_k(expected_ids, returned_ids, k)` —— 命中率，分母是期望数
2 `mrr(expected_ids, returned_ids)` —— 第一条命中的倒数排名，无命中为 0
3 `evidence_coverage(expected_refs, hit_source_refs)` —— 期望来源被覆盖的比例
4 `false_memory_rate(hits, evidence)` —— 返回的条目中，无 `source_refs` 或来源不在证据表里的比例
5 `injected_chars` / `budget_hit` —— 注入字符数与是否触顶
6 `latency_ms` —— 单次召回耗时（`perf_counter`，报告 p50 / p95）

每个指标都要有一个**手算得出预期值**的单元测试，不许只断言「大于 0」。

### 2.4 从真实库生成题库（`generate_from_db.py`）

· 输入：一个**只读**的 SQLite 库路径（用户自己复制到临时目录后传入）
· 输出：`queries.jsonl` + `evidence.jsonl`
· 脱敏硬要求：
　· 手机号、身份证号、学号、地址、邮箱、URL 一律正则替换为占位符（`<PHONE>`、`<ID>`…）
　· 人名统一替换为 `subj-a` / `person-1` 这类固定映射，映射表**不落盘**
　· 生成后用一组正则自检，命中就拒绝写出并报错
· 脚本必须**只读打开**（`mode=ro`），不得写库、不得 VACUUM、不得 ANALYZE
· 采样数可配（默认 100），每个切片按可生成数量分配，生成不了的要报告缺口而不是凑数

### 2.5 baseline 对照（这是本任务的价值所在）

`baselines.py` 至少要有四个：

| baseline | 说明 |
|---|---|
| `legacy` | `PipelineConfig` 全关（S3-20 之前的直进直出） |
| `pipeline` | 全开（抽取 + 去重 + 排序 + 出口门 + 预算） |
| `no_gate` | 全开但关掉出口门——用来量化「来源门」的代价与收益 |
| `no_rank` | 全开但关掉排序——用来量化三路打分到底有没有用 |

`runner.py` 跑完输出一张对照表 + 每切片明细，机器可读（JSON）与人读（Markdown）各一份。

## 3 · 允许改的路径

- `eval/**`（新建，含题库与 README）
- `tests/test_eval_metrics.py`（新建）
- `tests/test_eval_runner.py`（新建）
- `docs/deliveries/S3-21-交付说明.md`

## 4 · 禁止改的路径

- `src/**`（**一个字符都不许改**，评测不许为了通过而改被测对象）
- `tests/` 下除上面两个新文件以外的任何文件
- `pyproject.toml` 的运行时依赖（评测可以在 `[dev]` 里加，但不得引入重依赖；不引 torch）
- `main` 分支

> 如果你在评测中发现 Core 有 bug：**记下来写进交付说明，不要顺手修**。
> 修是另一个任务。评测者改被测代码，尺子就不准了。

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src eval
python -m eval.runner --baselines all   # 能跑通，产出对照表
```

必须覆盖：

· 六个指标各有手算校验
· 同一题库跑两次结果完全一致（除 latency）
· 题库 100 题、切片各 20、JSONL 每行字段齐全
· `generate_from_db.py` 在一份**含假手机号/假学号**的样本库上跑，输出里正则自检必须为 0 命中
· 空题库、单题、拒答题三种边界都能跑
· 对照表里 `legacy` 与 `pipeline` 至少在两项指标上有差异（否则说明接线没生效）

## 6 · 交付

必须真推：`git push -u origin s3/21-eval-harness`，附 `git ls-remote` 输出。
交付说明单独一次 `docs/deliveries)` 提交，哈希指向实现提交，并写清：
跑到现在的数字是什么、哪个 baseline 赢了、你怀疑 Core 有哪些问题（只记录不修改）。

最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
