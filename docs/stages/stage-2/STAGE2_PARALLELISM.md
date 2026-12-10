# Stage 2 并行度与文件归属（2026-12-03）

## 结论：现在同时派 3 份

并行度不由"能不能请到 agent"决定，由两件事决定：
1 依赖关系（S2-02 → S2-03 → S2-04 → S2-05 是硬链）
2 文件归属（两个 agent 改同一个文件必然打架）

所以做法是把"不碰同一文件的那部分"切出来先跑。

## Wave 2（现在，3 份并行）

| 谁 | 任务 | 只碰这些文件 | 依赖 |
|---|---|---|---|
| A | S2-02 Fake Adapters | `adapters/fakes.py`、`tests/conftest.py`、`tests/test_fakes.py` | 无（S2-00 已合入） |
| B | S2-04a 消息映射层 | `adapters/astrbot_mapping.py`、`tests/test_astrbot_mapping.py`、`docs/adapters_astrbot.md` | 只需 DTO，不需要 S2-03 |
| C | S2-05a 验收骨架 | `tests/test_integration.py`（骨架 + skip）、`docs/STAGE2_ACCEPTANCE.md`（模板）、`tools/s2_rollback_check.sh` | 无 |

三份互不重叠，可以同时开工，谁先交谁先合。

## Wave 3（Wave 2 合并后，2 份）

| 谁 | 任务 | 只碰这些文件 |
|---|---|---|
| A | S2-03 核心用例 | `application/service.py`、`tests/test_service.py` |
| B | S2-04b Shadow 比对 | `adapters/astrbot_shadow.py`、`tests/test_astrbot_shadow.py` |

B 要等 A 的 `recall` 签名稳定，实际是"半并行"：B 可以先写比对逻辑的纯函数部分。

## Wave 4（最后，1 份）

| 谁 | 任务 |
|---|---|
| B | S2-05b 把骨架填成真验收，跑端到端 + 回滚核对 |

## 为什么不再往上加

· 四个以上并行，验收会变成瓶颈——每份都要独立复验 + 变异测试，人家一次只能认真看一份
· 依赖链是硬的，硬凑并行只会让 agent 互相改同一份代码
· 文件归属一冲突，合并成本比串行还高

## 三条硬规矩

1 一个文件同一时刻只有一个主人
2 谁也不许改 `main`，一律分支 + `--no-ff` 合并
3 谁先交不算数，验过才算
