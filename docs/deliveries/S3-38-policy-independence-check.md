# 独立验收：Core 多字段缺项、三段纠正链、相似场次澄清（issue #38）

| 项 | 值 |
| --- | --- |
| 基准 | PR #37 head `2d34f694c5db5d102d46a269f753e75f795d96eb`（`stage3/pilot-policy-api`） |
| 验收分支 | `stage3/policy-independence-check` |
| PR 目标 | `stage3/pilot-policy-api`（#37 未合并） |
| 测试 | `tests/test_policy_independence_check.py` |
| 固定 wheel | `docs/deliveries/S3-37-data/wheels/cyrene_mind-0.1.0-py3-none-any.whl`（96,812 B） |
| wheel SHA-256 | `7c6775b5e80c2dd763498ad3fbccd09536e7cdc5071866e02d1223342f8be704` |
| 运行环境 | Python 3.12.16 / pytest 9.2.0；隔离 venv 仅装固定 wheel |
| 结论 | 7 passed / 3 xfailed / 0 failed；相似场次澄清通过，多字段缺项与三段纠正链当前值存在缺口 |

只新增测试与报告；未改 `src/cyrene_mind/policy`、未重建或替换 wheel。3 条 strict xfail 是刻意保留的失败证据；上游修复后会转为 XPASS，提醒更新断言。

## 构件一致性

- 从仓库归档件提取 wheel 后实测 SHA-256 = `7c6775b5e80c2dd763498ad3fbccd09536e7cdc5071866e02d1223342f8be704`，与 `wheels/SHA256SUMS`、`manifest.json` 一致。
- wheel 内策略源码的 git blob 哈希与 `2d34f69` 分支头一致：`__init__.py` `86dbe75f…`、`answer_policy.py` `9fd41849…`、`slot_support.py` `db8d4cca…`、`structured_reply.py` `29b8eed6…`、`temporal_select.py` `538a938b…`。
- 验收运行只导入 venv `site-packages` 中的 `cyrene_mind`，`sys.path` 不含仓库 `src`。

## 逐项结果

### 1. 多字段缺项：开始时间 + 楼号

夹具：`s1-time` 正文 `10月29日（周四）16:00 开班会，地点在教西二楼`，`event_time=2026-10-29T16:00:00+08:00`；写入临时 SQLite 后还原为 `RecallHit`。

| 问法 | 期望 | 实际 | 判定 |
| --- | --- | --- | --- |
| `班会几点开始、在几号楼` | `partial`，引用 `s1-time`，`must_state` 标出缺少楼号 | `answer`，引用 `s1-time`，`must_state=()` | 失败（strict xfail） |
| `班会几点开始、在哪`（正文无地点值） | `partial`，引用 `s1-time`，`must_state` 标出缺少地点 | `blank`，无引用，`must_state=("不得推测任何未给出的值",)` | 失败（strict xfail） |

错误分支：

- 楼号问法被解析为 `location_number`，但 `temporal_select._TIME_KINDS` 只含 `time` / `location`，该字段在 `select()` 里被静默丢弃；`missing` 只收集 `kind is None` 的字段，因此不会进入 `must_state`。
- 泛化「在哪」无地点值时，`_pick` 返回 `insufficient`，`select()` 立即整体返回 `insufficient`，先前已支持的时间 ID 被丢弃；`missing` 也不含 `location`，最终 `decide_answer` 落成 `blank`。

### 2. 三段纠正链 A → B → C

夹具：`chain-a`（10-20，`superseded_by=chain-b`）→ `chain-b`（10-25，`superseded_by=chain-c`）→ `chain-c`（11-02，链尾）；写入顺序故意打乱为 C / A / B。

| 问法 | 期望 | 实际 | 判定 |
| --- | --- | --- | --- |
| `现在班会地点在哪` | `answer`，完整证据 `("chain-c",)` | `clarify`，无引用，选项 `chain-b`、`chain-c`，`ask=None` | 失败（strict xfail） |
| `最早一次班会地点在哪` | `answer`，完整证据 `("chain-a",)` | `answer`，`("chain-a",)` | 通过 |
| 两段链对照：`现在班会地点在哪`（A → B） | `answer`，`("pair-b",)` | `answer`，`("pair-b",)` | 通过 |

错误分支：`_apply_chain` 把每条旧记录的 `superseded_by` 汇总成 `targets`，再把所有 ID 命中 `targets` 的候选都当作“新值”。三段链下 `targets={B,C}`，已被 C 覆盖的中间值 B 仍被选入 `news`；`len(news)=2` 走 `clarify`，链尾 C 没有被单独确认为当前值。两段链只有 `targets={B}`，所以能通过；缺口只在三段及以上出现。

### 3. 相似场次澄清

夹具：`ev-a`（2026-10-29 16:00，+08:00）与 `ev-b`（2026-11-05 16:00，+08:00），同一模板、仅日期不同；问法 `班会几点开` 不含日期限定，参照时刻 2026-12-07。

实际：`clarify`；`ask="你指的是哪一场？可选：2026-10-29、2026-11-05"`；`options` 两条，`evidence_id` 分别为 `ev-a` / `ev-b`，均带 `event_time` 与 `summary`。逐项回查临时 SQLite：选项 ID 均存在，`event_time` 与来源一致，`summary` 是来源正文前缀。

结论：通过。每项来源可回查，候选未超过 3 条，未先引用、未自行选一场。

## 对试用的影响

- 多字段场景会返回 `answer` 而不是 `partial`：宿主按四种结果接线时，会把“时间已知、楼号未知”当成完整回答，且没有任何 `must_state` 提示，存在把不完整信息说全的风险。修复前，涉及楼号/多字段的试用问法应降级为人工复核，或只暴露单字段时间问法。
- 泛化地点缺证据时整体落 `blank`：不会编造，方向安全，但会丢弃已命中的时间证据，召回体验偏保守；不影响事实正确性。
- 三段纠正链问“现在”会把中间旧值 B 与链尾 C 一起抛出澄清；用户可能重新确认已过期地点。试用阶段若要问“现在/当前”，应限制为两段链，或先由上游合并纠正链。
- 相似场次澄清可直接用于宿主：两个日期、两个证据 ID、两条摘要均可回查，未发现缺口。

## 复跑

源码模式（仓库内）：

```bash
python3 -m pytest tests/test_policy_independence_check.py -q -rxX
```

固定 wheel 模式（隔离 venv，确保不导入仓库 `src`）：

```bash
python3 -m venv /tmp/venv-s3-38
/tmp/venv-s3-38/bin/pip install --no-deps \
  docs/deliveries/S3-37-data/wheels/cyrene_mind-0.1.0-py3-none-any.whl pytest
/tmp/venv-s3-38/bin/python -m pytest -c /dev/null \
  tests/test_policy_independence_check.py -q -rxX
```

两次实测均为 `7 passed, 3 xfailed`；`ruff check tests/test_policy_independence_check.py` 通过。strict xfail 转为 XPASS 时说明缺口已修复，应移除对应 `xfail` 与 probe 断言。

## 未做

未修改策略源码、未重建/替换 wheel、未接生产库、未改 AstrBot 或插件 #5。
