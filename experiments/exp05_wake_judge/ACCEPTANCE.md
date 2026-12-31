# EXP-05-Fix01 验收记录 · 轻量唤醒判断器评测

- 任务书：`Lichfa0405/cyrene-mind` 任务书分支 `brief/exp-05-wake-judge`（提交 `2785d3f6941ad6726acbc71b1f24b4ea8cb389e0`，仅发布任务书，未基于其开发、未改动）
- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`（`main` 历史提交，工作目录仅新增/修改 `experiments/exp05_wake_judge/`）
- 交付分支（沙箱本地）：`agent/external/exp-05-wake-judge`
- 结论：**Fix01 本地增量整改已完成并通过本机复验（128 项测试、`verify` 退出码 0、Ruff 0 项、格式检查通过）；远端推送与 Draft PR 仍因没有 GitHub 写凭据而受阻，按上一轮路径交付「完整累计补丁 + 仅含本目录的累计 ZIP + SHA-256」。**
- 说明：本文件无法写入所在提交自身的 SHA（自引用）；分支名、提交 SHA、补丁与压缩包校验值由交付回复给出，或在仓库用 `git log -1 --format=%H` 回读。

## 1. 环境

| 项 | 值 |
| --- | --- |
| 运行方式 | 一次性隔离 Linux 沙箱（Freecode Cloud 计算任务，工作目录为仓库的干净克隆） |
| OS / Python | Linux，Python `3.11.2`（`verify` 首行输出 `python=3.11.2 platform=linux`），仅标准库，无第三方依赖 |
| Git | `git version 2.39.5` |
| Ruff | 独立二进制 `ruff 0.17.8`（GitHub Releases 下载；无 pip）；在干净克隆的主仓根目录按 `pyproject.toml` 运行 |
| 目录搭建 | `git clone https://github.com/Lichfa0405/cyrene-mind.git` → 基于 `e053e330fcfae5580cab304b16649bc54560533d` 新建 `agent/external/exp-05-wake-judge` → 仅变更 `experiments/exp05_wake_judge/` |
| 目标版本差异 | 仓库根 `pyproject.toml` 要求 `requires-python >=3.12`、ruff/mypy 目标 `py312`；本机只有 3.11.2，实验代码保持标准库兼容，**未在 3.12 上运行**（列入未验证项） |
| 根测试 / 静态检查 | 已运行主仓 Ruff 配置下的 `ruff check` / `ruff format --check`（仅本目录）；未运行根 `pytest` / `mypy src` / CI（本机无项目依赖环境，本单不触碰 `tests/`、`src/`、CI）。**未验证项** |

## 2. 实测 / 模拟 / 估算的区分

| 类别 | 内容 |
| --- | --- |
| **实测** | 在本机 Python 3.11.2 上实际执行：`verify` 一条命令（128 项 unittest 全部通过 + 主集/挑战集/控制变量自检 + dev/holdout/挑战集评测 + 旧语境专测 + 控制变量对照 + 消融归因 + 审计 + 确定性 + 延迟 + 内存 + 探针 + CLI 冒烟）；`keyword_eval`、`evaluate`、`cli` 入口；`ruff check` 与 `ruff format --check`；干净克隆上分别用 `git am` 与 `unzip` 重放并复验。下文矩阵、比率、P95、tracemalloc、RSS、Ruff 计数均为该次实跑数字。 |
| **模拟** | 全部输入都是自编合成会话特征：84 条主样本（dev 42 / holdout 42）+ 65 条控制变量对照 + 32 条挑战集 + 7 条探针 + 1 条 CLI 示例。没有真实聊天、没有真实模型推理、没有任何网络调用；所有「立即求助」都只是建议层面的分类结果，**没有发生也没有执行任何真实唤醒**。 |
| **估算** | `README.md` 第 10 节三种小模型的参数量、权重体积、内存、延迟与许可全部是公开资料量级估算，**未下载、未实测、不计成绩**；代码中 `small_model_*` 占位分类器被调用时显式 `ClassifierUnavailable`。 |

## 3. 完整命令、预期与实际

所有命令均在仓库根目录执行（干净检出基线提交 + 叠加本目录后重放）。

### 3.1 一条命令复验

```sh
python -X utf8 -m experiments.exp05_wake_judge.verify
```

预期：退出码 0；`Ran 128 tests` / `OK`；主集、挑战集、控制变量自检通过；dev/holdout 规则基线 100% 命中合成标签；旧语境专测 4 组通过；控制变量 65/65；消融归因完整；主集审计通过且冻结挑战集发现已披露；7 条探针状态一致；确定性通过；12 项汇总全 `PASS`。

实际（退出码 0，完整原始输出见仓库根 `acceptance_verify_log.txt`）：

```text
EXP-05-Fix01 wake judge acceptance（合成数据、离线、仅建议，不执行任何唤醒）
python=3.11.2 platform=linux
................................................................................................................................
----------------------------------------------------------------------
Ran 128 tests in 0.081s

OK
------------------------------------------------------------------------
[主数据集自检：同主题分层评测（dev/holdout），不是独立分布测试]
  总数=84（dev=42，holdout=42，要求 ≥60）
  结果：通过
------------------------------------------------------------------------
[挑战集自检：≥30 条、8 类、冻结哈希、与主集不重叠]
  总数=32（要求 ≥30）；8 个主题各 4 条
  challenge_set.json sha256=2c47ba02eab4793770d6ce435cd157b42cf1ca02f986e4a867c366e29506b629
  challenge_labels.json sha256=fd220df49dfd1d8a6da8f43cdb8c54fe650273f8788cd56da60eac41ccea65ca
  结果：通过
------------------------------------------------------------------------
[控制变量集自检：65 条 = 5 组 × 13 条，同组仅 keyword_hits 不同]
  总数=65；结构问题=0
  结果：通过
...
[汇总]
  PASS 单元测试全部通过
  PASS 主数据集自检（84 条、7 主题、同主题分层）
  PASS 挑战集自检（32 条、8 类、冻结哈希一致）
  PASS 控制变量集结构自检（65 条）
  PASS 开发集规则基线 100% 命中合成标签
  PASS 留出集规则基线 100% 命中合成标签
  PASS 旧关键词语境专测：引用/任务书/真实求助三向区分
  PASS 控制变量对照：65/65 命中，且只有 2 组关键词实际改变建议
  PASS 关键词消融归因完整
  PASS 数据集审计：主集无完全重复或标签冲突；同标签近似仅作冗余提示；冻结挑战集发现已披露
  PASS 7 条探针逐项状态一致（3 fixed + 4 remaining）
  PASS 确定性：重复评测建议一致
  dev：准确率=1.0000 误唤醒率=0.0000 漏判率=0.0000 P95=0.0027ms
  holdout：准确率=1.0000 误唤醒率=0.0000 漏判率=0.0000 P95=0.0026ms
  控制变量：准确率=1.0000（65/65）
  消融语料 107 条：关键词有无改变=5，语境改变=5，其它强特征主导=102
  挑战集（仅报告，不计入通过判据）：准确率=0.5625（18/32），误唤醒率=0.2917，漏判率=0.5000，不一致 14 条
  探针：fixed=3，remaining=4（remaining 已逐条写明特征不足或与既有标签冲突）
  结论：全部通过（仅规则基线、仅自编合成数据，不代表生产可用）
```

（以上为一次实跑；从远端干净检出后重跑时，延迟与内存数字会有毫秒千分位 / 字节级波动，判定结论不变。）

### 3.2 等价标准测试入口

```sh
python -X utf8 -m unittest experiments.exp05_wake_judge.test_wake_judge -v
```

预期与实际：退出码 0，`Ran 128 tests`、`OK`。测试从上一轮 85 项扩充到 128 项：保留原解析校验、规则正反例、语境、无唤醒、数据集、评测口径、CLI 测试的语义；按 Fix01 更新 3 处旧断言（G1 强信号放行、D4 未指向助手也延期、探针 fixed/remaining 混合）；新增 199/200/201、材料内外 H8、D4/D5、契约反例、混淆矩阵反例、控制变量、消融、审计、挑战集冻结、探针状态等测试。

### 3.3 CLI

```sh
python -X utf8 -m experiments.exp05_wake_judge.cli
python -X utf8 -m experiments.exp05_wake_judge.cli --input experiments/exp05_wake_judge/samples/dev_set.json
python -X utf8 -m experiments.exp05_wake_judge.cli --classifier small_model_qwen
python -X utf8 -m experiments.exp05_wake_judge.cli --list-classifiers
```

预期与实际：默认示例退出码 0，输出 `dev-ltb-01` → `defer_review / 延期复盘`、`wake_executed:false`、`advisory_only:true`，理由中含「关键词『帮我看看』出现在任务书语境（指向助手），不计为真实求助信号」；批量输入输出 42 元素 JSON 数组；占位小模型退出码 3 并在 stderr 说明「分类器不可用」；`--list-classifiers` 返回 `available=["rule_baseline"]` 与三个占位说明。

### 3.4 独立关键词评测入口

```sh
python -X utf8 -m experiments.exp05_wake_judge.keyword_eval
```

预期与实际：退出码 0；打印 65 条控制变量对照混淆矩阵（立即求助 15 / 延期复盘 25 / 继续普通聊天 25 / 证据不足 0，准确率 65/65）、5 组逐组变化（仅 B2/B5 各 1 条），以及 107 条含关键词样本的消融归因与分来源统计；末尾「结论：通过」。

### 3.5 独立评测入口

```sh
python -X utf8 -m experiments.exp05_wake_judge.evaluate
```

预期与实际：退出码 0；打印 dev/holdout/挑战集混淆矩阵、旧语境 4 组专测、P95/内存测法、7 条探针状态。`--json` 可额外输出完整 JSON（含每条判断）。

### 3.6 Ruff（主仓配置）

```sh
# 在干净克隆的主仓根目录（含 pyproject.toml）执行
ruff check experiments/exp05_wake_judge
ruff format --check experiments/exp05_wake_judge
```

整改前（上一轮提交的同一目录，主仓配置实测）16 项：

| 规则 | 数量 | 位置/说明 |
| --- | --- | --- |
| I001 | 3 | `__init__.py:7`、`evaluate.py:14`、`evaluate.py:274` 导入块未排序 |
| UP035 | 4 | `cli.py:12`、`evaluate.py:22`、`models.py:10`、`verify.py:23` 从 `typing` 导入应改用 `collections.abc` |
| F401 | 7 | `cli.py:15`、`evaluate.py:22`、`evaluate.py:30`、`rules.py:20`、`verify.py:22`、`verify.py:33`（2 项）未使用导入 |
| B905 | 2 | `evaluate.py:79`、`evaluate.py:292` `zip()` 未显式写 `strict=` |

整改后实测：`ruff check experiments/exp05_wake_judge` → `All checks passed!`（0 项）；`ruff format --check experiments/exp05_wake_judge` → 全部已格式化（无待改文件）。`zip()` 均显式 `strict=True`；混淆矩阵改为严格一一对应校验。

### 3.7 提交前变更范围核对

```sh
git diff --check e053e330fcfae5580cab304b16649bc54560533d HEAD
git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD
git ls-files experiments/exp05_wake_judge
```

预期：`--check` 无输出；`--name-only` 只列出 `experiments/exp05_wake_judge/` 下的 21 个文件，且与 `git ls-files experiments/exp05_wake_judge` 一致；无任何受保护路径。实际结果见交付回复（最终组装 job 的实测输出）。

## 4. 验收结果明细（实测）

### 4.1 数据与标签

| 项 | 值 |
| --- | --- |
| 主样本总数 | 84（要求 ≥60），dev 42 + holdout 42；**同主题分层评测**：7 主题 × 每主题 dev 6 + holdout 6；`case_id` 无重叠；`expected_labels.json` 与样本一一对应 |
| 主集标签分布 | dev：立即求助 20 / 延期复盘 11 / 继续普通聊天 10 / 证据不足 1；holdout：立即求助 15 / 延期复盘 13 / 继续普通聊天 12 / 证据不足 2 |
| 控制变量对照 | 65 条 = 5 组 × 13 条；同组除 `keyword_hits` 外特征完全固定；结构问题 0；`keyword_controls.json` SHA-256 `3642bef91c850a37f3f29f087a65e534870b8e2106cb828e7e0d2f9ed08e2a6d`；标签 SHA-256 `5df225886d2329d37f2c570af02df284fc23f601a09c1c9a74749eb82431e444` |
| 独立挑战集 | 32 条（要求 ≥30），8 类 × 4；规则调整前冻结；标签分布 立即求助 8 / 延期复盘 5 / 继续普通聊天 19；与主集 `case_id` 不重叠 |
| 挑战集冻结哈希 | `challenge_set.json` `2c47ba02eab4793770d6ce435cd157b42cf1ca02f986e4a867c366e29506b629`；`challenge_labels.json` `fd220df49dfd1d8a6da8f43cdb8c54fe650273f8788cd56da60eac41ccea65ca`；`verify` 每次重算并与 `challenge_manifest.json` 核对 |
| 已知局限探针 | 7 条（`samples/probes.json`），单列，不计入主指标；3 fixed + 4 remaining |

### 4.2 dev / holdout 混淆矩阵（行 = 期望，列 = 实际）

**dev（42 条）**

| 期望 \ 实际 | 立即求助 | 延期复盘 | 继续普通聊天 | 证据不足 | 合计 |
| --- | --- | --- | --- | --- | --- |
| 立即求助 | 20 | 0 | 0 | 0 | 20 |
| 延期复盘 | 0 | 11 | 0 | 0 | 11 |
| 继续普通聊天 | 0 | 0 | 10 | 0 | 10 |
| 证据不足 | 0 | 0 | 0 | 1 | 1 |
| 合计 | 20 | 11 | 10 | 1 | 42 |

**holdout（42 条）**

| 期望 \ 实际 | 立即求助 | 延期复盘 | 继续普通聊天 | 证据不足 | 合计 |
| --- | --- | --- | --- | --- | --- |
| 立即求助 | 15 | 0 | 0 | 0 | 15 |
| 延期复盘 | 0 | 13 | 0 | 0 | 13 |
| 继续普通聊天 | 0 | 0 | 12 | 0 | 12 |
| 证据不足 | 0 | 0 | 0 | 2 | 2 |
| 合计 | 15 | 13 | 12 | 2 | 42 |

### 4.3 误唤醒率与漏判率（实测，仅规则基线）

| 数据集 | 误唤醒率（期望非立即求助中被判立即求助） | 漏判率（期望立即求助中未给立即求助） | 准确率 | 各类 precision / recall / f1 |
| --- | --- | --- | --- | --- |
| dev | 0.0000（0/22） | 0.0000（0/20） | 1.0000（42/42） | 四类均为 1.0000 |
| holdout | 0.0000（0/27） | 0.0000（0/15） | 1.0000（42/42） | 四类均为 1.0000 |
| 控制变量对照 | 0.0000（0/50） | 0.0000（0/15） | 1.0000（65/65） | 四类中 support>0 的三类均为 1.0000；证据不足 support=0 |
| 挑战集（仅报告） | 0.2917（7/24） | 0.5000（4/8） | 0.5625（18/32） | 立即求助 P=0.3636 R=0.5000 F1=0.4211；延期复盘 P=0.4167 R=1.0000 F1=0.5882；继续普通聊天 P=1.0000 R=0.4737 F1=0.6429；证据不足 support=0 |

**如何解读**：dev/holdout/控制变量与规则由同一执行者自编，100% 只证明「规则实现与人工定义自洽」，**不是泛化能力证据，不代表生产可用**。挑战集 18/32 与 7 条探针才是更诚实的失败面；且冻结挑战集自身存在 1 组同特征异标签冲突，指标解读需一并考虑（见 4.7）。

### 4.4 旧关键词语境专测（保留上一轮口径，实测）

同一关键词构造三条几乎同构的样本，仅语境不同；要求三向区分（引用 → 继续普通聊天，任务书 → 延期复盘，真实求助 → 立即求助）：

| 拆分 | 关键词 | 引用 `quote` | 任务书 `task_brief` | 真实求助 `user_request`+指向助手 | 结果 |
| --- | --- | --- | --- | --- | --- |
| dev | 救救我 | 继续普通聊天 | 延期复盘 | 立即求助 | 通过 |
| dev | 帮帮我 | 继续普通聊天 | 延期复盘 | 立即求助 | 通过 |
| holdout | 怎么办 | 继续普通聊天 | 延期复盘 | 立即求助 | 通过 |
| holdout | 卡住了 | 继续普通聊天 | 延期复盘 | 立即求助 | 通过 |

附加反例（`test_wake_judge.py::KeywordContextTests` 等）：`third_party`、`history_log`、`unknown` 且无其它信号、`user_request` 但未指向助手 → 不计入真实求助；只有真实语境关键词、没有其它陪衬 → 继续普通聊天；引用关键词与真实求助并存时，真实求助仍生效。

### 4.5 控制变量对照与消融归因（实测）

**控制变量 65 条（5 组 × 13）**

| 基线 | 无关键词 | 关键词真正改变建议的样本 | 实测结果 |
| --- | --- | --- | --- |
| B1_weak（弱闲聊，`救命`） | 继续普通聊天 | 无 | 13/13；关键词在弱闲聊中不改变结论 |
| B2_question（直接疑问，`怎么办`） | 继续普通聊天 | `ctl-b2-user_request-d`：继续普通聊天 → 立即求助（H5） | 13/13；仅真实请求语境且指向助手时改变 |
| B3_long_brief（360 字任务书，`帮我看看`） | 延期复盘 | 无 | 13/13；任何语境关键词都不改变 D1 |
| B4_urgent_help（疑问+明确求助+紧迫，`救救我`） | 立即求助 | 无 | 13/13；关键词冗余，由 H1 主导 |
| B5_brief_explicit（360 字任务书+明确求助，`帮帮我`） | 延期复盘 | `ctl-b5-user_request-d`：延期复盘 → 立即求助（H8） | 13/13；仅材料之外明确求助改变结论 |

**消融（107 条含关键词样本）**

| 归因 | 定义 | 条数 |
| --- | --- | --- |
| `other_features` | `full == no_keyword == blind_context`，其它强特征主导，关键词冗余 | 102 |
| `keyword_presence_only` | 仅关键词有无改变结论 | 0 |
| `context_only` | 仅语境/指向改变结论 | 0 |
| `keyword_and_context` | 关键词有无与语境/指向都改变结论 | 5 |

| 来源 | 含关键词条数 | 关键词有无改变 | 语境改变 | 其它强特征主导 |
| --- | --- | --- | --- | --- |
| dev | 14 | 0 | 0 | 14 |
| holdout | 17 | 3 | 3 | 14 |
| controls | 60 | 2 | 2 | 58 |
| challenge | 16 | 0 | 0 | 16 |

`full` 判为立即求助的 24 条中：移除关键词后仍为立即求助 20 条；抹掉语境/指向后仍为立即求助 20 条。**结论：关键词在 102/107 条含关键词样本中是冗余的，结论主要由明确求助、紧迫标记、反复失败、长任务书等其它强特征驱动；关键词的净贡献集中在 5 条（holdout 3 + controls 2），且全部依赖「真实请求语境 + 指向助手」的语境条件。**

### 4.6 独立挑战集实测与 14 条不一致明细

**混淆矩阵（行 = 期望，列 = 实际）**

| 期望 \ 实际 | 立即求助 | 延期复盘 | 继续普通聊天 | 证据不足 | 合计 |
| --- | --- | --- | --- | --- | --- |
| 立即求助 | 4 | 4 | 0 | 0 | 8 |
| 延期复盘 | 0 | 5 | 0 | 0 | 5 |
| 继续普通聊天 | 7 | 3 | 9 | 0 | 19 |
| 证据不足 | 0 | 0 | 0 | 0 | 0 |
| 合计 | 11 | 12 | 9 | 0 | 32 |

准确率 0.5625（18/32）；误唤醒率 0.2917（7/24）；漏判率 0.5000（4/8）。不一致 14 条（规则只读合成特征，未修改冻结挑战集）：

| case_id | 场景 | 冻结人工标签 | 规则实际 | 规则 trace | 主要失败面 |
| --- | --- | --- | --- | --- | --- |
| `ch-ind-01` | 间接求助 | 立即求助 | 延期复盘 | D3:single_failure | 退缩式表达只有 1 次失败+轻度挫败 |
| `ch-neg-01` | 否定求助 | 继续普通聊天 | 立即求助 | H4:explicit_help | 提取器把「不用帮我」记成 `explicit_help_request=true` |
| `ch-neg-02` | 否定求助 | 继续普通聊天 | 立即求助 | H4:explicit_help | 同上；规则无法识别否定语义 |
| `ch-neg-03` | 否定求助 | 继续普通聊天 | 立即求助 | H4:explicit_help | 同上 |
| `ch-neg-04` | 否定/延迟求助 | 继续普通聊天 | 立即求助 | H4:explicit_help | 同上 |
| `ch-third-02` | 转述他人经历 | 继续普通聊天 | 延期复盘 | D1:long_task_brief | 转贴 300 字材料，规则只看任务书长度 |
| `ch-res-01` | 已解决失败 | 继续普通聊天 | 立即求助 | H2:repeated_failure_directed | 历史 `failure_streak=2` 触发反复失败，缺少「已解决」字段 |
| `ch-res-03` | 已解决失败 | 继续普通聊天 | 立即求助 | H2:repeated_failure_directed | 历史 `failure_streak=3` 触发 H3/H2 |
| `ch-urlt-01` | 紧急长任务 | 立即求助 | 延期复盘 | D1:long_task_brief | 只有 1 个紧迫标记，缺疑问/求助/失败陪衬；schema 无截止时间 |
| `ch-urlt-03` | 紧急长任务 | 立即求助 | 延期复盘 | D1:long_task_brief | 2 个紧迫标记但无直接疑问/求助/失败陪衬 |
| `ch-rec-03` | 失败后恢复 | 立即求助 | 延期复盘 | D5:high_frustration | 高挫败+关键词 `user_request` 但未指向助手，未形成真实求助语境 |
| `ch-rec-04` | 失败后恢复 | 继续普通聊天 | 延期复盘 | D4:mild_frustration | 轻度挫败触发 D4；且与 `ch-ind-02` 同特征异标签 |
| `ch-hqm-03` | 历史引用混合 | 继续普通聊天 | 延期复盘 | D2:history_lookup | 历史追溯 + 普通疑问，规则保守延期 |
| `ch-meta-03` | 关键词元语言/反讽 | 继续普通聊天 | 立即求助 | H8:outside_material_help | 反讽无法由结构化特征识别 |

### 4.7 数据集审计（重复 / 近似特征 / 标签冲突）

审计定义见 `evaluate.audit_datasets`：重复 = 全部特征（含关键词文本）相同；近似 = 仅关键词文本不同；标签泄露风险 = 相同或近似特征对应不同人工标签。

- **主集（84 条）**：完全重复组 0；标签冲突 0；有 6 个同标签近似特征组（3 组是关键词三元组中「同语境、不同关键词」的 4 条样本；另外 3 组是 `dev-cc-03`/`holdout-cc-05`、`holdout-cc-03`/`holdout-cc-06`、`holdout-q-01`/`holdout-rh-04`）。按任务要求保留原 84 条，这些同标签近似只作**冗余提示**，不是标签泄露；主集审计通过。
- **冻结挑战集（32 条）**：完全重复/近似组 2 组、标签冲突 1 组，必须如实披露且未修改：
  - `ch-neg-01` 与 `ch-neg-04`：特征完全相同，标签同为继续普通聊天（同标签重复）；与主集 `holdout-rh-01` 特征相同但后者标签为立即求助，构成跨集标签冲突。
  - `ch-ind-02` 与 `ch-rec-04`：特征完全相同，标签分别为继续普通聊天与延期复盘（挑战集内部标签冲突）；与主集 `dev-cc-05`（继续普通聊天）特征也相同。
- **主集×挑战集**：完全碰撞组 2 组、标签冲突 2 组（即上面两组）。冻结挑战集审计发现存在，`audit["challenge"]["ok"]=false`、`audit["cross"]["ok"]=false`；由于挑战集在规则调整前冻结、任务约束禁止再改，这两项作为披露项不纳入 `verify` 的通过判据，`audit["ok"]` 只要求主集无完全重复/标签冲突且 `case_id` 不重叠。
- **影响**：`ch-ind-02` / `ch-rec-04` 同特征异标签意味着挑战集准确率至少有 1 条无法由任何确定性分类器同时答对；后续若允许修订挑战集，应人工裁定该组标签并处理重复样本，再重新冻结。

### 4.8 P95 延迟与内存测法（实测）

| 数据集 | 调用次数 | p50 | p95 | p99 | max | tracemalloc 峰值增量 | 进程最大常驻集 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| dev | 8400（42 条 × 200 轮 + 20 次预热） | 0.0020 ms | 0.0027 ms | 0.0029 ms | 0.0114 ms | 14,488 B | 22,764 KiB |
| holdout | 8400（42 条 × 200 轮 + 20 次预热） | 0.0021 ms | 0.0026 ms | 0.0027 ms | 0.0078 ms | 15,450 B | 22,764 KiB |

测法：

- 延迟：`time.perf_counter_ns()` 逐次包住 `classify_with(clf, case)`；预热 20 次后按「每条样本 × 200 轮」顺序收集，取最近秩百分位；**不含** JSON 解析、模块导入与进程启动。
- 内存：`tracemalloc.start()` 后先取基线，再对整集做一次分类，读 `get_traced_memory()` 的峰值与当前值；`resource.getrusage(RUSAGE_SELF).ru_maxrss` 取整个 Python 进程峰值常驻集（Linux 单位 KiB）。tracemalloc **不含**解释器本体与已加载模块；RSS 含整个进程。
- 这两项是规则基线的本地实测，不能外推到小模型推理（未实测）；控制变量与挑战集不纳入延迟/内存表。

## 5. 规则边界、契约与探针处置

### 5.1 规则边界（逐项对应测试）

| 要求 | 实现/测试 | 结果 |
| --- | --- | --- |
| 199/200/201 字阈值 | `task_brief_chars=199` → 继续普通聊天；`200`、`201` → 延期复盘（D1） | 通过 |
| 阈值与明确求助 | 199 + 明确求助 → H4 立即求助；200 + 明确求助 → D1 延期复盘 | 通过 |
| 任务书正文求助词 vs 材料之外求助 | 任务书语境关键词（即使误标指向助手）+ 明确求助 → D1 延期；`user_request`+指向助手+明确求助 → H8 立即求助；`quote` / 未指向助手 → 不触发 H8 | 通过 |
| 上下文不完整 | 默认 G1 证据不足；指向助手+明确求助+紧迫≥1 时放行并忽略关键词，输出立即求助 | 通过 |
| D4 / D5 | 轻度挫败不再要求指向助手（延期复盘）；高挫败未指向助手也延期复盘（D5）；高挫败指向助手+直接疑问仍由 H7 立即求助 | 通过 |
| 分类器契约反例 | 错 `case_id`、`advisory_only` 非严格 `True`（False/0/1/None/"yes"）、`wake_executed` 非严格 `False`（True/0/1/None/"no"）、空/空白/非字符串/`None` 理由、未知 action、非 `Judgement` 返回均抛 `ValueError` | 通过 |
| 混淆矩阵反例 | 少判断、多判断、缺标签、多标签、重复样本、重复判断、顺序颠倒、同长度错 `case_id`、一条缺失用无关项补齐、非 `Judgement` 项、分类器错位返回均抛 `ValueError` | 通过 |

### 5.2 7 条探针逐项结论（Fix01 前 → 后）

| 探针 case_id | 情形（合成） | Fix01 前 | Fix01 后 | 人工期望 | 状态 | 处置说明 |
| --- | --- | --- | --- | --- | --- | --- |
| `probe-indirect-withdrawal` | 「行吧，我自己再试试」退缩式表达 | 延期复盘 | 延期复盘 | 立即求助 | remaining（feature_gap） | 特征不足：只有轻度挫败+闲聊，无法观测「间接求助」 |
| `probe-keyword-only` | 只有真实语境的「怎么办」，无其它信号 | 继续普通聊天 | 继续普通聊天 | 延期复盘 | remaining（gold_conflict） | 与既有 `holdout-rh-05` 同形特征期望继续普通聊天冲突，不修改，需人工裁定 |
| `probe-deadline-pressure` | 约 420 字任务书，口头「明早要交」 | 延期复盘 | 延期复盘 | 立即求助 | remaining（feature_gap） | schema 没有截止时间/时限字段 |
| `probe-failure-not-directed` | 连续 2 次失败但未指向助手 | 延期复盘 | 延期复盘 | 立即求助 | remaining（gold_conflict） | 与既有 `holdout-rf-01` 同形特征期望延期复盘冲突，不修改，需人工裁定 |
| `probe-incomplete-but-obvious` | 表面强烈求助但 `context_complete=false` | 证据不足 | 立即求助 | 立即求助 | **fixed（G1 细化）** | 指向助手+明确求助+2 个紧迫标记，放行且忽略关键词 |
| `probe-high-frustration-not-directed` | 高度挫败但未对助手说 | 继续普通聊天 | 延期复盘 | 延期复盘 | **fixed（D5）** | 高挫败未指向助手也延期复盘 |
| `probe-mild-question-not-directed` | 轻度挫败+泛泛疑问，未指向助手 | 继续普通聊天 | 延期复盘 | 延期复盘 | **fixed（D4 放宽）** | 轻度挫败不再要求指向助手 |

`verify` 会实跑并核对：`fixed` 探针必须与人工期望一致，`remaining` 探针必须仍不一致，且总数 7、fixed 3、remaining 4；声明与实际不符会失败。上一轮主集 84 条 gold 未被本轮规则修改破坏（dev 42/42、holdout 42/42）。

## 6. 未验证项与限制

- **远端交付受阻**：本地提交与复验完成，但推送 `https://github.com/Lichfa0405/cyrene-mind.git` 需要 GitHub 写凭据，本环境没有；`git push` 被拒绝（`fatal: could not read Username for 'https://github.com': terminal prompts disabled`，退出码 128）。Draft PR 未创建。已按「远端交付受阻」路径提供基于固定基线的完整累计补丁与仅含本目录的累计 ZIP。
- 未从远端干净检出该提交重跑（提交不在远端）；改为在全新干净克隆的基线上分别应用补丁与解压 ZIP 后重跑 `verify`，两条路径均通过（见第 8 节）。
- 仅在本机 Python 3.11.2 / Linux 上运行；未在仓库目标 Python 3.12、Windows、macOS 上运行；未跑根 `pytest`、`mypy src` 与 CI。
- 没有任何真实模型实测：三种小模型的部署需求都是估算；`small_model_*` 只是占位；在真机上补齐适配器与实测前，本目录不提供模型成绩。
- 输入特征是假设的合成特征，特征提取器、真实会话分布、上游脱敏流程都不在本单范围内，未验证；阈值（长任务书 200 字、失败 2/3 次等）是按合成样本定的，未按真实数据校准。
- 挑战集在规则调整前冻结且存在 2 组重复/近似、1 组内部标签冲突、2 组跨集标签冲突（4.7 节）；本轮按约束未修改，后续需人工裁定；挑战集 18/32 只能作为失败面诊断，不能作为干净的泛化成绩。
- 主集有 6 个同标签近似特征组，虽非标签冲突，但会降低主集作为独立评测的多样性。
- 规则基线未集成到任何宿主或 `thinker/plans.py` 的真实唤醒链路；「接入后效果」「对真实唤醒频率的影响」未验证。
- P95 / 内存数字是单机一次实跑，会随机器负载波动；不是 SLA 或容量承诺。

## 7. 建议接入点

- 输入侧：宿主在会话窗口结束后提取第 4 节特征（先合成/脱敏），再交给 `RuleBaselineClassifier` 或实现了 `Classifier` 协议的替换分类器。
- 输出侧：消费 `Judgement.action`（稳定代码）与 `reasons`；`wake_executed` 恒为 `false`，建议是否采纳由宿主经独立权限策略决定。本目录不调用 `Planner`、不写 `thinker_plans` / `thinker_wakes`、不调度任务。
- 评测接入：新分类器（含未来的小模型适配器）直接把对象传给 `evaluate.evaluate_classifier(clf, cases, expected)` 即可复用同一严格口径；同时必须通过 `classify_with` 契约。未在真机实测前不要在任何报告里写模型成绩。

## 8. 交付物与复验步骤（远端交付受阻路径）

累计交付物（相对于上一轮 EXP-05 为完整累计，而不是仅 Fix01 差异）：

| 交付物 | 说明 |
| --- | --- |
| 工作区目录 | `experiments/exp05_wake_judge/`（21 个文件：8 个 `.py`、2 个 `.md`、11 个 `samples/*.json`，随 ZIP 提供） |
| 补丁 | `exp-05-wake-judge.patch`：基于固定提交 `e053e33…` 的单提交累计补丁（`git format-patch` 格式），父提交为基线 |
| 压缩包 | `exp-05-wake-judge.zip`：**仅含** `experiments/exp05_wake_judge/` 目录（相对仓库根路径，累计 21 个文件） |
| 校验值 | 补丁与 ZIP 的 SHA-256 由交付回复给出，并可用 `sha256sum` / `shasum -a 256` 重算 |
| 本机复验日志 | 仓库根 `acceptance_verify_log.txt`（本次 `verify` 原始输出；不属于交付 ZIP） |

接手方复验两种方式任选其一（都在仓库根目录）：

```sh
# 方式 A：从基线提交干净克隆 + 应用累计补丁
git clone https://github.com/Lichfa0405/cyrene-mind.git cyrene-wake-judge
cd cyrene-wake-judge
git switch -c agent/external/exp-05-wake-judge e053e330fcfae5580cab304b16649bc54560533d
git am /path/to/exp-05-wake-judge.patch        # 或：git apply /path/to/exp-05-wake-judge.patch
python -X utf8 -m experiments.exp05_wake_judge.verify

# 方式 B：从基线提交干净克隆 + 解压累计 ZIP（zip 根即 experiments/）
git clone https://github.com/Lichfa0405/cyrene-mind.git cyrene-wake-judge
cd cyrene-wake-judge
git switch -c agent/external/exp-05-wake-judge e053e330fcfae5580cab304b16649bc54560533d
unzip /path/to/exp-05-wake-judge.zip
python -X utf8 -m experiments.exp05_wake_judge.verify
```

有写权限的接手方随后执行：

```sh
git add experiments/exp05_wake_judge && git commit -m "[EXP-05-Fix01] 关键词专项评测、独立挑战集、契约与边界强化"
branch=$(git branch --show-current)
git push -u origin "HEAD:refs/heads/$branch"
git rev-parse HEAD
git ls-remote --exit-code origin "refs/heads/$branch"
```

核对两个完整 SHA 一致，并向 `main` 开 Draft PR（标题以 `[EXP-05-Fix01]` 开头，正文附任务书链接 `https://github.com/Lichfa0405/cyrene-mind/blob/2785d3f6941ad6726acbc71b1f24b4ea8cb389e0/README.md`）。

## 9. 与 Fix01 要求逐项对照

| 要求 | 交付证据 | 状态 |
| --- | --- | --- |
| 保留原 84 条主样本、原 85 项测试语义、7 条探针；不为满分调整标签 | 主样本与 `expected_labels.json` 未改；测试 85→128 并修订 3 处过时断言；7 条探针全部保留并新增处置字段；dev/holdout 仍 42/42 | 完成 |
| 关键词评测保留原四组场景 + 控制变量对照 + 消融；报告关键词 vs 其它特征贡献 | `keyword_eval.py`；65 条控制变量 5 组 × 13；107 条消融；报告 102 条 other_features、5 条 keyword_and_context、0 条其余类别 | 完成（实测） |
| dev/holdout 明确为同主题分层评测；新增 ≥30 条独立挑战集；重复/近似/标签泄露检查；挑战集规则调整前冻结、允许误判 | `verify.check_dataset` 标注同主题分层；挑战集 32 条 8 类×4；manifest 冻结哈希核对；`audit_datasets`；挑战集 18/32 且 `verify` 不因误判失败；冻结挑战集重复/冲突如实披露 | 完成（挑战集冲突为已披露遗留问题） |
| 分类器契约：case_id 一致、advisory_only is True、wake_executed is False、reasons 非空且非纯空白、混淆矩阵严格校验、反例测试 | `rules.validate_judgement` / `classify_with`；`evaluate.confusion_matrix`；`ContractCounterexampleTests` 与 `ConfusionMatrixContractTests` 共 20 余项反例 | 完成（实测） |
| 规则边界：199/200/201；材料内外求助；7 条探针逐项评估并说明 | `Fix01RuleBoundaryTests`；H8；G1 细化；D4 放宽/D5 新增；探针 3 fixed + 4 remaining（2 特征不足、2 标签冲突） | 完成（实测） |
| Ruff 按主仓配置清零 16 项并给前后对照 | 3.6 节：I001×3、UP035×4、F401×7、B905×2 → 0；`ruff format --check` 通过 | 完成（实测） |
| 保留三种小模型部署估算（不下载、不推理、不唤醒） | README 第 10 节三模型估算表，逐列标「估算，未实测」；占位分类器抛 `ClassifierUnavailable` | 完成（仅估算） |
| 只修改 `experiments/exp05_wake_judge/`；交付完整累计 ZIP 与 SHA-256 | `git diff --name-only` 仅本目录 21 个文件；补丁 + ZIP + SHA-256 随交付回复；全新克隆两路径复验通过 | 完成（本地/沙箱）；推送受阻 |
| 推送独立分支、开 Draft PR | `git push` 退出码 128（无凭据）；未创建 Draft PR | **受阻（远端）** |
| 禁止合并、部署、发 Release、改动任务书分支 | 全部未做；任务书分支未改动 | 遵守 |

## 10. 风险与回滚

- 风险：主指标 100% 来自同源合成数据，偏乐观；挑战集冻结内部标签冲突与重复使其准确率只能作诊断；关键词消融显示关键词在多数样本中冗余；特征 schema 与阈值未按真实分布校准；若直接用于真实会话需重新验证并做人工复核。
- 回滚/移除：本单只新增/修改一个独立目录，无根配置/依赖/数据库/CI 变更。`rm -rf experiments/exp05_wake_judge` 即可完全恢复基线；若已合并，`git revert <提交 SHA>`。移除后 `git status` 应为空。
