# Round 4 承诺补丁 · 独立验收记录

> 验收方：DSH（独立复核，不自我批准）　日期：2026-12-10（Asia/Shanghai）
> 基线：公开仓 `https://gitee.com/lcf-ego/cyrene-mind` HEAD = `90f9bf4d996b026b43e98fea30b0791cc89a0b45`
> 工作分支：`agent/dsh/commitment-round4`，提交 **`e053e330fcfae5580cab304b16649bc54560533d`**
> 补丁来源：用户附件 `cyrene-mind-commitment-round4.patch`（55 KB，sha256:41969530…）

## 1 · 补丁应用

`git apply --check` 干净通过，实际改动恰好三个文件（与附件一致）：

| 文件 | 状态 |
|---|---|
| `src/cyrene_mind/application/commitment.py` | 新增（568 行） |
| `src/cyrene_mind/application/service.py` | 修改（+5，config 只读属性） |
| `tests/test_commitment_intake.py` | 新增（17 条用例） |

## 2 · 两项重点验证（用户指定的验收条件）

### 场景 1 · 只有未确认记录时返回空 → **通过**

用例 `test_only_unconfirmed_records_return_nothing`：库里只有规则抽取的
未确认 PROSPECTIVE（带计划时间词、与查询词面重合），`find_commitments`
一律返回空——确认门把「kind 相同但未确认」的记录挡在承诺之外。

### 场景 2 · 前 128 条都是未确认记录时，查一条也能找回 → **通过**

用例 `test_unconfirmed_records_filling_the_candidate_pool_cannot_hide_the_commitment`，
断言链完整（测试体逐条核对过）：

1. 前置一：候选池宽度（128）内全是未确认记录，一条已确认的都没有；
2. 前置二：窗口放宽到 129，已确认承诺正好排在第 129 位；
3. 漏召成因复现：经 `service.recall(limit=128)` 时已确认承诺不在候选里；
4. **修复生效**：`find_commitments(limit=1)` 仍返回且只返回那条已确认承诺
   （`confirmation == "explicit"`，正文 = 原话）；
5. 出处回查：`store.get_event` 取回原始事件，`payload["text"]` 等于原话；
6. 边界不破：无关主题返回空、另一主体返回空。

相邻挤占用例 `test_unconfirmed_record_cannot_crowd_out_the_confirmed_commitment`
（未确认排第 1、已确认排第 2，limit=1）同样通过。

补丁定向套件全量：**17/17 passed**。

## 3 · make check（容器无 make，按 Makefile 逐条等价执行）

| 步骤 | 命令 | 结果 | 失败项 |
|---|---|---|---|
| lint | `ruff check .` | **18 errors（exit 1）** | 全部为**基线既有**：eval/ 12 处 + tests/ 6 处 import 排序；在干净 `90f9bf4` 上 stash 对照重跑同样 18 个 → **补丁零新增** |
| typecheck | `mypy src` | **Success，0 issues**（31 files） | 无 |
| test | `pytest -q` | **780 passed**（26.7s） | 无 |

ruff 的 18 个错误是仓库历史遗留（`pyproject.toml` 的 ruff exclude 只排了
文档/快照目录，eval 与 tests 未排），与本补丁无关；是否清理属仓库维护决策，
不在本单范围。

## 4 · 提交与推送

- 提交：`e053e33`（分支 `agent/dsh/commitment-round4`，基于 `90f9bf4`）
- 已推送：**GitHub** `Lichfa0405/Cyrene-Mind`（用户私有仓）+ **本地 Gitea**
  `172.17.0.1:3000/lichfa/cyrene-mind-private`，分支名一致
- **未合并**：main 未动（GitHub 与公开 Gitee 的 main 均仍为 `90f9bf4`）
- **未动生产**：全程临时 SQLite（tmp_path），未触碰任何生产库/AstrBot/部署

## 5 · 未验证项（如实记录）

- 真机 AstrBot 宿主内的端到端流程（本单为 Core 层离线验证）
- ruff 18 个基线错误的清理（属仓库维护决策）
- 万条级以上记录量的性能（本轮未压测；上轮 v2 验收记录过千条级 <90ms）

## 6 · 结论

**通过，提交待审。** 两项重点验证均通过；make check 等价三件套中 test 与
typecheck 全绿，lint 的 18 个错误经基线对照确认全部为既有问题、补丁零新增。
等待人工复核与合并决策（本验收方不自我批准）。