# 派发单 · R2 记忆与人格系统扩展调研（深度版）

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`051a131`
> 你的分支：`r2/memory-and-persona-research`　worktree：`../wt-r2`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-r2 -b r2/memory-and-persona-research 051a131
cd ../wt-r2
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

---

## 1 · 这份任务和 R1 的区别

R1 看了三个项目，回答了「能不能直接用」。结论是都不能直接带依赖，只借鉴设计。

R2 要回答的是**更靠前的问题**：我们还没想到的机制有哪些？哪些能拿来改进 Core？

所以这一轮 **时间放宽到 5 个工作日**，允许你读得更细、看得更多。宁可慢，不要浅。
凡是你没有真读源码、只看了 README 或者博客的结论，必须标 `未读源码`，不许混进已核结论里。

## 2 · 必看清单（六组，每组至少完整读 2 个项目）

### A 组 · 记忆架构与分层
`mem0ai/mem0`（R1 看过，这次重点看它的 graph memory 与其存储适配接口）
`letta-ai/letta`（重点：sleep-time agent、block 的 read_only 语义）
`topoteretes/cognee`（重点：它的 pipeline 与 schema 定义方式）
`getzep/graphiti`（重点：时序知识图谱，边的时间有效性）

### B 组 · 抽取与巩固
`agiresearch/A-mem`（重点：记忆演化与链接）
`OSU-NLP-Group/HippoRAG`（重点：类 PageRank 的检索，个人化 PageRank 参数）
`MemTensor/MemOS`（重点：分层记忆与热度衰减）
`King-Song/distributed-memory`（如不存在就跳过，在报告里写「未找到」）

### C 组 · 检索与存储
`asg017/sqlite-vec`（重点：能不能在纯 SQLite 上做向量检索，依赖多重）
`Tencent/TencentDB-Agent-Memory`（如无则跳过）
`facebookresearch/faiss`（只看 IVF/HNSW 的实现边界与许可证，不要求读全）
`qdrant/qdrant`（只看它的过滤 + 向量混合查询接口设计）

### D 组 · 上下文与压缩
`microsoft/LLMLingua`（R1 看过，这次重点看它的压缩率指标定义）
`google-deepmind/... `（如不确定项目名，就找「context compression / prompt compression」近一年的官方实现，自行判断并说明来源）
`NVIDIA/...`（同上：找 KV cache 压缩方向的官方 repo，说明你最终选了谁、为什么）

### E 组 · 人格、情绪与关系建模
`joonspk-research/generative_agents`（重点：memory stream + reflection + retrieval 打分三件套）
`Character.AI` 公开技术说明（无 repo，读公开文档即可）
`OCC 情绪模型` / `PAD 三维情绪模型` 的学术综述（至少各读一篇，给出引用）
`Big Five` 人格向量的常用问卷与打分方式（只读方法，不采集任何真实用户数据）

### F 组 · 记忆的评测方法
`LongMemEval` / `MemBench` / `LoCoMo` 一类记忆评测基准（至少两个）
重点：它们怎么定义「记住了」，我们能不能用同样的指标自查

## 3 · 每个项目都要填的九栏

1 项目与版本（commit / tag，取证日期）
2 LICENSE 原文结论（Apache / MIT / AGPL / 商业限制，注意 AGPL 与 SSPL 要单独标红）
3 基础依赖重量（官方清单条数，是否拖 torch / 数据库服务）
4 核心机制（用自己的话讲清，不许抄 README 段落）
5 它解决的问题（对应我们哪个痛点，没有就写「与我们无关」）
6 可复用等级：`可直接复用` / `只借鉴设计` / `不采用`（沿用 R1 三档判据）
7 若借鉴：具体借什么（结构、参数、评分公式、接口形态）
8 验证方法：怎么用我们自己的样本证明它有效（写实验设计，不要执行）
9 风险与坑（已知失败模式、许可证雷区、维护活跃度）

## 4 · 时间安排（放宽，但要分批）

· **第 1 批（第 2 个工作日结束前）**：A 组 + F 组交上来，先让人看一眼方向对不对
· **第 2 批（第 4 个工作日结束前）**：B、C 两组
· **第 3 批（第 5 个工作日结束前）**：D、E 两组 + 总表与结论

分批交付不是催你，是为了防止方向偏了还闷头写五天。

## 5 · 产出结构

```
docs/research/r2/01_A_记忆架构.md
docs/research/r2/02_B_抽取与巩固.md
docs/research/r2/03_C_检索与存储.md
docs/research/r2/04_D_上下文压缩.md
docs/research/r2/05_E_人格与情绪.md
docs/research/r2/06_F_评测方法.md
docs/research/r2/07_总对照表.md      ← 机器可读，一行一个项目
docs/research/r2/08_Stage4候选清单.md ← 按价值/成本排序，给下阶段用
docs/deliveries/R2-交付说明.md
```

`07` 用固定列，一行一个项目，方便后续脚本解析。
`08` 每条要写：解决什么痛点、预估工作量（S/M/L）、依赖风险、是否需要契约变更。

## 6 · 红线

· **全程只读**：clone 到临时目录，不 pip install 任何被调研项目，不把它们写进 `pyproject.toml`
· 不改 `src/`、`tests/`、`pyproject.toml`、`docs/stages/stage-3/STAGE3_PLAN.md`
· 不把真实用户数据、聊天原文、个人信息写进任何文档
· 不推 `main`
· 每条结论必须有出处（commit / 文件路径 / 官方文档链接）；标 `未读源码` 的不算已核结论

## 7 · 验收

· 六组齐全，每组至少两个项目真读过源码
· 九栏无空缺；空缺写「未取证」并说明原因
· `07` 总表可被脚本解析（列数固定）
· `08` 候选清单每条都能对应到具体痛点，不许写「提升效果」这种空话
· 许可证结论抽查无误（验收方会挑 3 个项目独立核一遍）

## 8 · 交付

分批推送同一个分支：`git push -u origin r2/memory-and-persona-research`，每批都贴 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交。
每批最后一条消息只报四行：批次、提交哈希、ls-remote 结果、本次新增文档路径。
