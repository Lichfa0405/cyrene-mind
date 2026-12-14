# 公开基线补记：显式承诺

本页只补充 [旧阶段记录](../PROJECT_STATUS.md) 未覆盖的承诺功能。以下结论固定到两个公开仓的源码，不代表后续分支、运行环境或验收结果。旧计划、历史测试数不能替代当前版本的复测。

## Core：登记不等于确认

`cyrene-mind` · `e053e330fcfae5580cab304b16649bc54560533d`

- [CommitmentIntake](../src/cyrene_mind/application/commitment.py) 先记录输入事件，再生成进程内候选。待确认时已有输入事件，但还没有已确认承诺。提议和确认都会校验来源，包括会话、消息和正文哈希。只有显式确认并成功写入的承诺，才应由该入口找回。
- 这条写入路径要求 `enable_extraction=False`。打开自动提取时，`record_input` 和 `confirm` 都会在写入前拒绝操作。
- `find_commitments` 按主体查询 `PROSPECTIVE`，先过滤出 `confirmation="explicit"`，再截取候选池、匹配并限制条数。不能让未确认记录挤掉已确认项。指定主题未命中时返回空，不拿别的承诺代答。

复核入口：[承诺回归测试](../tests/test_commitment_intake.py)，包括候选池被未确认项占满、重复投递、重开后查询和来源不一致等场景。

## Memory：宿主身份与命令边界

[cyrene-memory](https://github.com/Lichfa0405/cyrene-memory/tree/92a65c3bec81b090693165996d2632cd7dac9e64) · `92a65c3bec81b090693165996d2632cd7dac9e64`

`main.py` 的 `/cyrene_commit`、`/cyrene_confirm` 和 `/cyrene_commitments` 是 AstrBot 适配入口，只接受通过私聊判断和平台、账号授权映射的请求。`commitment_entry.py` 通过 `legacy_pipeline()` 调用 Core；确认时比对主体、平台和账号。重启后未确认候选需重新登记，这与从持久库找回已确认承诺是两件事。

该边界只适用于上述命令。此版本的任务黑板仍按用户和标题写入，没有修订号冲突检查；不能把承诺确认机制视为所有任务写入都已受保护，也不能据此推断已有自动执行能力。
