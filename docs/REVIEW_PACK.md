# 召回候选审核包：本轮暂缓，未开盲评

**[先看本轮审核卡](../eval/results/review_hold/review.md)** · [机器可读结果](../eval/results/review_hold/review.json) · [开发回执](../eval/results/review_hold/dev_receipt.json) · [冻结清单](../eval/results/review_hold/review-pins.json)

[公开候选 #4](https://github.com/Lichfa0405/cyrene-mind/pull/4) 把开发集正确数从 76 提到 92，增加的 16 题全部是原本不该返回记录的题。问题出在已经公开的旧回归集：放映时间和场地同时更新，候选只保留了新时间，把新场地滤掉了。虽然旧集从 8/12 升到 9/12，仍有一个原先正确的用例退步。**零提名，新盲评未运行；不能试部署。**

[独立复核](../eval/disclosed_audit/disclosed_receipt.json) 只用三组公开合成题（100 + 16 + 12）。[未开盲评记录](../eval/disclosed_audit/blind_seal.json) 只标识封存材料、绑定开发回执和说明未运行原因，没有盲题或分数。不要把这 128 道熟题写成独立盲测。检索正确也不等于最终回答正确。

## 复核这一份包

使用 Python 3.12 和 Git。在含本页的审核分支运行，另备一个**干净的候选副本**，例如 `../candidate`。该副本须包含基线和候选的 Git 对象及祖先关系，HEAD 是被测提交；不需要启动应用或安装模型。不要把审核分支当成候选检出。

| 核对项 | 当前冻结值 |
| --- | --- |
| 基线（公开 #2） | `5ae06a21ce5c83fd98fa7d8bc1bbe705d00587f9` |
| 候选（公开 #4） | `99c2cc06f48c62f889c8d92db3b344534be34246` |
| 开发回执采集时间 | 2026-12-15 00:01:59 UTC |
| 最迟失效时间 | 2026-12-22 00:01:59 UTC；代码或证据变化即提前失效 |

在已有副本的前提下，一条命令即可离线重建并核对中文卡片：

```bash
python -B -m eval.review_pack --repo ../candidate \
  --pins eval/results/review_hold/review-pins.json \
  --receipt eval/results/review_hold/dev_receipt.json \
  --audit-dir eval/disclosed_audit \
  --check eval/results/review_hold/review.md
```

- 删去 `--check` 和末尾路径，只重建、不比对旧卡片。核对 JSON 时把最后一行改为 `--format json --check eval/results/review_hold/review.json`。
- 退出 **0** 只表示资料自洽；本轮输出必须是 `verdict=hold`、`proposal=null`、`blind_status=not_run`、`reason=zero_nominees`。没有批准、合并、执行或部署入口。
- 退出 **1** 表示证据不完整、版本不符、时效不符、统计冲突或保存的审核卡与复算不一致；标准输出为空。先停止，核对原始独立记录，不能自己改时间或把旧题补成盲评。退出 **2** 表示命令参数错误。
- 默认有效期 7 天，从开发回执的采集时间开始。可指定 `--max-age-days 1` 至 `7` 缩短或保持窗口；窗口变化会改变生成内容。过期后保留原卡供追溯，不能重新当作有效审核包，也不要为续期反复试同一套盲题。

如要另行复跑开发集，在已核对过的 #4 副本运行 `PYTHONPATH=src python -B -m eval.evidence_dev`。比较的是完整标准输出（含末尾换行）的 SHA-256；重跑熟题只说明结果可重复，不会获得新提名。本审核工具自身不导入或执行候选代码。

## 怎样防止旧结果跟着新改动走

1. **核代码。** 本地 Git HEAD 和完整提交必须一致；相对基线只能新增 `eval/evidence_candidate.py`、`eval/evidence_dev.py`、`tests/test_evidence_candidate.py`。逐文件核对工作树字节，拒绝未提交修改、非忽略的未跟踪文件和跳过检查的索引条目。建议用 LF 检出，避免换行转换。
2. **核证据。** `review-dev-pins-v1` 清单把两个提交、变动文件、冻结时间和指纹、开发回执、独立复核和未开盲评记录绑定起来。采集不可早于题库冻结或候选提交，封存回执不可早于采集，均不可来自未来。文件修改时间不参与。回执哈希按原始字节计算。
3. **核结论。** 复算两边 128 题的标签、组别、前后正确性、分组计数和逐题摘要，核对只从原前两条中保序筛选，以及旧更新题丢失的必要记录。开发回执只公布安全异常总数，本适配器只接受两项均为零、能用全零标记复原原始摘要的情形。已暂缓的 #4 不能换一种回执格式冒充盲评。
4. **核卡片。** `pack_sha256` 按去掉该字段的 JSON 对象取 SHA-256：UTF-8、键排序、保留中文、不含额外空白。`--check` 会先复核当前输入，再比对整份保存文件的字节，不信任旧卡上的结论。
5. **保留边界。** 这些哈希不是签名。须从可信渠道核对当前冻结清单及独立回执；离线工具不核实远端最新分支、出具者身份和题库保密性。不传入生产库、聊天或账号资料。

## 另看虚构样例与未来接口

```bash
python -B -m eval.review_pack --demo
python -B -m eval.review_pack --demo --format json
```

`source=demo` 是虚拟时钟与虚构的 48 题样例，用来演示“改善 2 题、退步 1 题，仍暂缓”。**不是本轮成绩。** 该模式不读 Git 或文件，也不能和真实输入混用。

将来若另有合格候选和真正的 `blind-recall-v2` 回执，使用 `review-pins-v1` 清单（保留本轮清单的基线、候选、范围、冻结提交、冻结时间、题库、评分器及回执摘要；不含 `captured_at`、`seal_sha256`、`disclosed_sha256`、`baseline_receipt_sha256`）。采集时间来自当次盲评回执，不传 `--audit-dir`。逐题复算 6 组各 8 题，出现隔离、来源或保序问题、丢失必要证据、退步、整组零正确或无改善即暂缓。最好的结果也只是 `review_only`，仍须人工判断。

## 回退和测试

本轮没有更改运行路径。停止离线实验、保留原策略即可。若需复核，另用干净副本检出上表基线，核对 `git rev-parse HEAD`，运行 `PYTHONPATH=src python -B -m eval.iteration_cycle` 验证[原流程](ITERATION_CYCLE.md)。不要重置现用仓库或修改生产配置。

工具测试：`python -m pytest -o addopts='' -q tests/test_review_pack.py`，仅使用合成资料和临时本地仓库。
