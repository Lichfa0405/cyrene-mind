# Stage 3 单账号旁路复验手册

候选版本隔离验收 44/44。操作前重新确认现场插件版本与 Shadow 开关。

## 固定验收对象

- 插件 `e518a50d4cc208d2a635658a4d3f27fe64d4cf40`。[插件隔离验收回执](https://github.com/Lichfa0405/astrbot_plugin_cyrene_memory/pull/3#issuecomment-7459232572)
- Core wheel `cyrene_mind-0.1.0-py3-none-any.whl`，源码 `2375b6c1a4747b6595184f8200501b781e114b90`，SHA-256 `853110496258a4955f6e71b274da26bcf53777c42471089f74f61a83d3d42959`。[构件记录](WHEEL-0.1.0-2375b6c1.md)
- AstrBot 4.30.3 / Python 3.12.14。复验只授权现有单账号私聊与 Core 一致性副本。网页 QQ 转接入口与投递路由分别核对，映射只覆盖已明确授权的主体。

[首次真机试用记录](STAGE3-LIVE-TRIAL-20261206.md) 与插件 PR 初版正文描述了临时清缓存实现。已验收的候选按来源拒绝旧模块，依靠 AstrBot 完整重启加载已安装 wheel。

## 变更前由昔涟确认

1. 核对现网插件提交、Shadow 配置、宿主解释器、服务重启方式、当前 PID 和旧回包健康。备份插件、配置及现有依赖状态，确认旧插件与恢复依赖所需构件可本地取到。
2. 用 `sha256sum` 核对候选 wheel。用同一解释器在隔离进程核对 Core 的模块路径和包版本。若安装元数据含 SHA-256，则与固定 wheel 比对；缺哈希时，直接把已安装包文件与该 wheel 内对应条目的哈希比对，并记录覆盖范围。核对副本路径和正式库路径分离，并记录只读查询得到的 `memories / events / source_refs` 基线。
3. 用户需批准一次短维护窗口，明确授权昔涟部署固定候选、按需安装固定 wheel、更新旁路配置、完整重启 AstrBot，并在异常或结束时恢复旧基线。记录回退可能需要再次重启。发现现场版本或授权范围不符时暂停。

## 已授权后的复验顺序

1. 部署固定插件，将 Shadow 指向一致性副本。仅配置已确认的单账号私聊映射。完成一次宿主进程重启，检查 PID 更新及原有回包链路正常。
2. 从已授权的网页 QQ 转接私聊触发预定召回，找与本次消息对应的新 `shadow_diff`。若 QQ 直连也已获得明确映射和本轮授权，单独记一条对照。以隔离回放验证群聊、未授权身份、缺映射或来源不符时跳过，避免用真实陌生账号做试验。
3. 验证正常回包、固定跳过原因与脱敏计数。复查副本库计数和正式库的只读快照或计数，核对本轮旁路零写入。历史计数只供对照，报告使用现场基线。
4. 出现启动异常、回包异常、候选来源错误、无 diff、越权命中或写入迹象即结束试用。恢复备份中的插件与配置，确保 Shadow 关闭。若更换过依赖，恢复原依赖状态，按需重启宿主并验证正常回包、关闭后的召回和无新增旁路打点。即使通过，本轮也按短试用回退旧基线。

验收详情回填插件 PR #3，记录固定 SHA、重启与回退结果、影子 diff 计数、跳过原因、库基线与复测。长期启用和可信回忆注入分别由后续验收决定。

## 2026-12-07 现网复验

完整重启后，11:27:29 的授权私聊出现新 `shadow_diff`，原有回复链路正常。该次 4 字查询返回 legacy 8 / shadow 10 / common 0。两库复核计数均为 memories 268 / events 4929 / source_refs 268，副本 WAL 仍为 0 字节。此记录用于验收旁路链路，召回质量需要用带期望证据的查询评估。

回退已恢复插件 `7dcfa39`，Shadow 关闭，映射恢复为备份中的 `None`。11:28:42 回退重启结束，正常回包，多轮对话无新增旁路打点，两库计数维持 268 / 4929 / 268。[真机回执](https://github.com/Lichfa0405/astrbot_plugin_cyrene_memory/pull/3#issuecomment-7470805659) · [回退核验](https://github.com/Lichfa0405/astrbot_plugin_cyrene_memory/pull/3#issuecomment-7470872641)

### 构件验证（2026-12-07 补齐）

上一版留下的「运行时 wheel 哈希未完成」缺口，已补做现场核对。此次安装的 `direct_url.json` 中 `archive_info` 实测为空对象。

已完成的核对：

1. **构件本体**：wheel 实测 SHA-256 = `85311049…d42959`，与固定记录逐字节一致，文件 79612 字节。
2. **运行时一致性**：`cyrene_mind` 的 `__file__` 位于已安装发行包目录内，版本 `0.1.0` 与记录一致；`RECORD` 逐条校验 32/32 通过。该检查验证安装文件与所用 `RECORD` 一致。
3. **独立比对**：将固定 wheel 内 25 个代码文件与宿主 `site-packages` 的对应文件逐个比对 SHA-256，25/25 一致，零差异、零缺失。此计数不含 `.dist-info`。[比对回执](https://github.com/Lichfa0405/Cyrene-Mind/pull/22#issuecomment-7471575828)
4. **来源校验分支**（在隔离 worktree 上直接调用 `core_shadow._verify_provenance`，不触碰现网进程）：

| 用例 | 结果 |
| --- | --- |
| 现场真实 `archive_info: {}` | 通过 |
| 正确 SHA-256 | 通过 |
| 同版本错误 SHA-256（`deadbeef`） | 拒绝 `core_artifact_mismatch` |
| 无 `direct_url.json` | 通过 |
| `archive_info` 为字符串（原验收提交 `e518a50`） | 抛 `AttributeError` |
| 发行包版本 `0.0.9` | 拒绝 `core_version_mismatch` |

结论与后续：

- 「缺哈希即跳过」不成立。实现是**哈希非空且不等才拒绝**，缺字段时放行，安全边界只剩「模块位于发行包内 + 版本等于 `0.1.0`」。这与本次运行校验到的证据一致，验收可继续。
- 由此，`direct_url.json` 不能作为本轮运行时哈希证据；安装版 `RECORD` 自校验与固定 wheel 的文件比对各自记录。
- 插件后续提交 `e836900` 将异常结构归入 `core_provenance_unreadable`。该提交的专项回归与此前 `e518a50` 的真机记录分别保留。[修复回执](https://github.com/Lichfa0405/astrbot_plugin_cyrene_memory/pull/3#issuecomment-7471575462)
