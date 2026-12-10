# 派发单 · S3-02 内容哈希预去重

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`051a131`
> 你的分支：`s3/02-content-hash-dedup`　worktree：`../wt-s3-02`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-02 -b s3/02-content-hash-dedup 051a131
cd ../wt-s3-02
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 1 · 背景

宿主实测（`docs/migration/05_宿主实测数据_20261204.md`）发现两件事，都指向同一个缺失：

· `memory_atoms` 3571 条，`memory_atoms_fts` 只有 3076 条 —— 约 495 条没进索引
· 两库规模差一个量级，重复与近似重复没有统一口径

写入前没有内容级去重，同一个事实会被反复存成多条，召回时挤占预算。

## 2 · 你要做什么

新建 `src/cyrene_mind/application/dedup.py`，做**内容哈希预去重**，不改动 Ports。

1 `content_hash(text: str) -> str`
　· 归一化后再哈希：去首尾空白、压缩连续空白、统一全角半角标点、大小写折叠（中文不受影响）
　· 用 sha256；归一化规则写成常量表，便于审计
2 `DedupPlanner`
　· 输入：一批候选 `MemoryRecord`
　· 输出：`DedupPlan(keep=..., drop=..., conflicts=...)`
　· 规则：同 `subject_id` + 同 `content_hash` → 只留一条（保留 importance 更高者，同分留时间更早者）
　· 同 hash 但 `kind` 不同 → 不算重复，两边都留，并在 plan 里标注
　· 跨 `subject_id` **永不去重**（不同人的同一句话不是重复）
3 产物只做决策，**不写库**；写入仍由 `MemoryApplicationService` 负责
4 统计输出：输入条数、保留、丢弃、冲突数、按 kind 分组

## 3 · 允许改的路径

- `src/cyrene_mind/application/dedup.py`（新建）
- `tests/test_dedup.py`（新建）
- `docs/deliveries/S3-02-交付说明.md`

## 4 · 禁止改的路径

- `errors.py`、`domain/models.py`、`application/ports.py`、`application/service.py`
- `application/extraction.py`（S3-01 正在做）
- `adapters/**`、`tests/conftest.py`、其他既有测试
- 生产库、运行中的插件目录
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
```

必须覆盖：完全相同的两条只留一条、仅空白/标点差异也判重、kind 不同不判重、
跨 subject 不判重、importance 高的胜出、统计数字正确、输入空列表返回空计划。

## 6 · 交付

必须真推：`git push -u origin s3/02-content-hash-dedup`，附 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交。
最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
