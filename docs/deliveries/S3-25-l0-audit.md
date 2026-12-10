# 派发单 · S3-25 L0 画像审计

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准：**以你 clone 到的 `origin/main` 为准**
> 你的分支：`s3/25-l0-audit`　worktree：`../wt-s3-25`

## 0 · 取代码

```
git clone https://lcf-ego:GITEE_TOKEN_PROVIDED_SEPARATELY@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
BASE=$(git rev-parse origin/main)
echo "基准提交 = $BASE"
git worktree add ../wt-s3-25 -b s3/25-l0-audit "$BASE"
cd ../wt-s3-25
```

`BASE` 由上面那条命令现取，**不要照抄任何写死的哈希**（上一轮写死的 hash 在远端取不到，白跑一轮）。
把这个值记进交付说明第一节。

## 1 · 为什么卡在这一步

Core 库里有 268 条记忆，其中 `kind='semantic'` 的 45 条是 L0 恒定画像。L0 每轮全量前插进 prompt，是最贵也最该干净的一层。

它出过事故：反思器把「瘦身进度」这类过程性废话写了进去，真实事实被挤占，发现时已堆了十几条。

**在清点之前，任何「L0 进快照」「前缀稳定化」都是在脏地基上砌墙。**

## 2 · 你要做什么

### 2.1 写 `tools/s3_25_audit.py`

```
python tools/s3_25_audit.py --input uploads/l0_profile.jsonl [--plugin uploads/plugin_l0.jsonl] [--json out.json]
```

四类检查，每类输出 `id / 原文 / 判据 / 建议动作`：

**一 · 撞 key 与同义重复**
同一个 `key` 多条；或 key 不同而内容指同一件事。给出建议保留哪条、合并后写什么。

**二 · 非事实内容（本单重点）**
L0 只放不会变的事实。下列一律判污染，并给去向（降 L1 / 降 L2 / 删）：
· 过程描述：「正在做…」「进度 60%」
· 情绪转述：「他今天心情不错」
· 操作日志：「重启了服务」「跑了一次测试」
· 时效内容：「这周要交作业」

**三 · 形态问题**
`content` 超 120 字；空串、纯标点、「暂无」「待补充」；`created_at` 与内容里的时间自相矛盾。

**四 · provenance 断点**
`l0_profile.jsonl` 的 `id` 与 `plugin_l0.jsonl` 的 `id` 对账：45 条里多少能对上、多少对不上。
对不上说明这一条在迁移后被改过或删过——按「孤儿条目」单独列。

硬性要求：

1 **只读**：脚本不许有写文件系统的分支，除 `--json` 指定的输出
2 **判据写成可读规则表**（正则 + 阈值），放在代码常量里，报告附同一份
3 **每条给证据**：id + 原文前 40 字
4 **计数可复现**：报告里每个数字后面跟一条能直接跑的命令
5 **不扩类**：想加第五类，写进报告「不确定项」，不要自行开类

### 2.2 数据从哪来（重要：不在你的机器上）

**你的沙箱里没有 `core.db`，也没有 `/root/backup`。** 派单人另行发送四个附件：

| 文件 | 条数 | 字段 |
| --- | --- | --- |
| `l0_profile.jsonl` | 45 | `id, key, category, content, created_at, confidence` |
| `plugin_l0.jsonl` | 46 | `id, key, category, value` |
| `memories.jsonl` | 268 | `id, kind, content, importance, created_at` |
| `events_sample.jsonl` | 600 | `id, kind, content, occurred_at, source_system` |

本单只用到前两个；后两个是给 S3-27 的，一起收到不用管。

已核实的事实（写报告时可直接引用）：L0 45 条；插件 `l0_profile` 46 行，**比 Core 多 1 行**——多的那行可能就是第四类要抓的孤儿，值得先看一眼。

**没收到附件时**：先交脚本、测试与报告骨架，四类清单留空、计数标「待数据」。
数据到位再补，**不算返工**。不要把「没数据」写成「检查通过」。

### 2.3 报告

`docs/deliveries/S3-25-L0审计报告.md`，五节：

0 · 结论摘要（三行内：45 条里几条脏、四类各几条）
1 · 四类清单（每条一行）
2 · 数字对账（计数 + 复现命令）
3 · 清理顺序建议（先删什么后合什么，给理由）
4 · 不确定项

## 3 · 允许改的路径

- `tools/s3_25_audit.py`（新建）
- `tests/test_s3_25_audit.py`（新建，内存样本验判据）
- `docs/deliveries/S3-25-L0审计报告.md`（新建）

## 4 · 禁止改的路径

- `src/cyrene_mind/**`、`eval/**`、`tools/s3_22_*.py`、`tools/inventory_readonly.py`
- 任何 `.db` 文件；`main` 分支

> 需要动实现或契约时**停下来提案**，附理由与影响面。

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs        # 0 skipped，原有测试不能红
ruff check .
mypy src
```

外加样本演练：

```
python tools/s3_25_audit.py --input uploads/l0_profile.jsonl --plugin uploads/plugin_l0.jsonl --json /tmp/s325.json
python -c "import json;d=json.load(open('/tmp/s325.json'));print({k:len(v) for k,v in d['findings'].items()})"
```

预期：四类都有输出（可以为 0，但必须真跑过）；报告计数与打印一致。
没收到附件时，这一步改为内存样本自测，并在交付说明标「待真实数据复核」。

## 6 · 交付

**推送目标只有一个**：`git@gitee.com:lcf-ego/Cyrene-Mind.git`（或你 clone 用的同一地址）。
推到沙箱仓库、镜像、fork 都算没推——派发方会在**这个**仓库上 `git ls-remote` 核对分支是否存在。

```
git push origin HEAD:s3/25-l0-audit
git ls-remote origin refs/heads/s3/25-l0-audit
```

推不上去就 `git bundle create s325.bundle "$BASE"..HEAD` 把文件传回。

交付说明单独一次 `docs(deliveries)` 提交，写清：基准提交、判据表、四类实际计数、provenance 孤儿数、还没解决的部分。

最后一条消息只报四行：分支、实现提交哈希、ls-remote 输出、交付说明路径。
