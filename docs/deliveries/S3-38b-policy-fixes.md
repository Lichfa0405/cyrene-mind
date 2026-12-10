# 修复：多字段地点缺项与三段纠正链当前值（issue #38）

| 项 | 值 |
| --- | --- |
| 修复分支 | `stage3/policy-fix-38` |
| 基线 | `stage3/policy-independence-check`（PR #39，`f2b43c43`） |
| 验收依据 | `tests/test_policy_independence_check.py`（3 条原 strict xfail 转绿） |
| 固定 wheel | `docs/deliveries/S3-37-data/wheels/cyrene_mind-0.1.0-py3-none-any.whl`（未重建/未替换） |
| wheel SHA-256 | `7c6775b5e80c2dd763498ad3fbccd09536e7cdc5071866e02d1223342f8be704` |
| 结果 | 验收 14 passed；连同 public API 回归 20 passed；t01–t13 13/13、g01–g05 6/6；ruff + mypy strict 通过 |

只改策略实现与验收断言；未改 wheel、未接生产库、未改 AstrBot 或插件 #5。原验收报告 `S3-38-policy-independence-check.md` 保留为修复前证据。

## 修复内容

### 1. 多字段缺项保留时间引用并标缺项

- `temporal_select._TIME_KINDS` 纳入 `SlotKind.LOCATION_NUMBER`，楼号问法不再被 `select()` 静默丢弃。
- `select()` 改为逐字段累计结果：单字段 `insufficient` 不再立即整体返回，而是记入 `missing` 后继续；有其他字段已支持时返回 `partial`，全部无证据时才返回 `insufficient`。
- `answer_policy._LABEL_ZH` 增加 `location_number -> 楼号`，`must_state` 现在输出 `必须说明缺少：楼号` / `必须说明缺少：地点`。
- 问「几号楼 / 哪个楼 / 哪栋楼」时只认 `\d{1,3}\s*号楼`，避免 `教东 301 教室` 之类教室号被当成整栋楼（保住锁定用例 g04 的 `blank`）。
- 楼号所在分句含 `取消 / 作废 / 撤销 / 废止 / 停用 / 不再` 时不算当前楼号；判定只看楼号所在分句，不跨分句牵连别的楼号。

### 2. 三段纠正链问当前值只给链尾

- `_apply_chain` 的 `news` 再过滤 `superseded_by is None`，只有链尾才算当前值。
- `A → B → C` 问「现在」现在返回 `answer` + `("chain-c",)`；中间值 B 不再进入候选项。
- 两段链（`A → B`）与「最早」问法行为不变；链尾不在候选内时返回 `insufficient`，不再拿过期旧值兜底。

## 守卫回归

- `test_building_question_rejects_classroom_number`：`班会地点在几号楼` + 仅 `教东 301 教室` → `blank`、无引用。防止 `LOCATION_NUMBER` 纳入 `_TIME_KINDS` 后，教室号被当成整栋楼作答。
- `test_current_question_without_chain_tip_stays_blank`：A→B、B→C 但链尾 C 未召回，问「现在」→ `blank`、无引用。防止拿已被覆盖的 B 兜底。
- `test_cancelled_building_number_keeps_time_and_flags_missing`：`班会 16:00 开始，原定 5 号楼已取消，新地点另行通知` + 问 `班会几点开始、在几号楼` → `partial`、`("cancel-time",)`、`must_state=("必须说明缺少：楼号",)`。已取消的旧楼号不能当当前值，时间证据照常保留。
- `test_valid_building_number_still_answers`：`班会 16:00 开始，地点在 5 号楼` + 同一问句 → `answer`、无缺项。有效楼号仍可作答。

## 修复前后对照

| 场景 | 修复前 | 修复后 |
| --- | --- | --- |
| `班会几点开始、在几号楼` | `answer`，引用 `s1-time`，`must_state=()` | `partial`，引用 `s1-time`，`must_state=("必须说明缺少：楼号",)` |
| `班会几点开始、在哪`（无地点值） | `blank`，无引用 | `partial`，引用 `s1-time`，`must_state=("必须说明缺少：地点",)` |
| 三段链 `现在班会地点在哪` | `clarify`，选项 `chain-b` / `chain-c` | `answer`，`("chain-c",)` |
| 三段链 `最早一次班会地点在哪` | `answer`，`("chain-a",)` | 不变 |
| 两段链 `现在班会地点在哪` | `answer`，`("pair-b",)` | 不变 |
| 链尾未召回 `现在班会地点在哪`（A→B，C 缺失） | `answer`，`("gap-b",)`（已过期） | `blank`，无引用 |
| 相似场次 `班会几点开` | `clarify`，两候选可回查 | 不变 |
| 旧楼号已取消 `班会几点开始、在几号楼` | `answer`，引用 `cancel-time`（已取消的 5 号楼被当当前值） | `partial`，引用 `cancel-time`，`must_state=("必须说明缺少：楼号",)` |
| 有效楼号 `班会几点开始、在几号楼`（`地点在 5 号楼`） | `answer` | 不变 |
| g04 `班会地点在几号楼`（仅有 `301 教室`） | `blank` | `blank`（新增窄匹配保护） |

## 回归口径

- 独立验收：`tests/test_policy_independence_check.py` → **14 passed**（无 xfail，含 4 条守卫回归）。
- 公开入口四态：`tests/test_policy_public_api.py` → **6 passed**（与上项合计 20 passed）。
- 锁定时序用例：t01–t13 判定、完整证据 ID、澄清候选 → **13/13**。
- 生成留白用例：g01、g02a、g02b、g03、g04、g05 → **6/6**。
- `ruff check --select E4,E7,E9,F,I,UP,B src/cyrene_mind/policy tests/test_policy_independence_check.py` → 通过。
- `mypy --strict src/cyrene_mind/policy` → 通过。
- 未在本沙箱完整复跑全仓 749 项；上列为本次改动直接相关的回归。

## 复跑

```bash
python3 -m pytest tests/test_policy_independence_check.py tests/test_policy_public_api.py -q
python3 -m ruff check src/cyrene_mind/policy tests/test_policy_independence_check.py
python3 -m mypy --strict src/cyrene_mind/policy
```

固定 wheel 模式（确认改动只在源码，wheel 未动）：

```bash
sha256sum docs/deliveries/S3-37-data/wheels/cyrene_mind-0.1.0-py3-none-any.whl
# 7c6775b5e80c2dd763498ad3fbccd09536e7cdc5071866e02d1223342f8be704
```

## 未做

未重建/替换 wheel、未修改 `stage3/pilot-policy-api` 上的 #37 验收记录、未接生产库、未启用开关。同一记录同时答出两个字段时 `evidence_ids` 仍会重复该 ID，本次未改。
