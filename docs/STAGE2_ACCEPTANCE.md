# Stage 2 验收报告

> 状态：**已填**（S2-05b 集成验收，13 处原 skip 已全部转真用例）
> 基准：S2-04 合并后的 Commit `843f7fb`　报告人：`Trae（S2-05b）`　验收时间：`2026-12-04 08:20 CST`
> 任务书：`docs/archive/tasks/S2-05-integration-acceptance.md`　派发单：`docs/dispatch/S2-05a-acceptance-scaffold.md`、`S2-05b`　DoD 出处：`docs/stages/stage-2/STAGE2_PLAN.md` §1
> 环境：Linux x86_64（`all-in-one-96-vci-ltrtq`），Python `3.12.15`，全新 `.venv`；**非 AstrBot 宿主**，宿主相关核对见 §6 / §7 的「未取证」说明

## 0 · 填表规则（先读，不然这份报告没有证据价值）

1. 结论只有三种：**通过 / 不通过 / 未取证**。空着、「基本可用」、「应该是通的」都不算结论。
2. **skip 不算通过**。`pytest -q` 里还有 skipped 时，对应 DoD 只能记「未取证」。本仓库的
   端到端骨架 `tests/test_integration.py` 在 S2-02/S2-03 合入前是**故意 skip** 的，那是
   「还没跑」，不是「跑过了」。
3. 每条结论都要能顺着「证据」一栏的命令原文复现。贴命令、贴输出、贴时间，不写「已验证」。
4. 实测与 DoD 冲突时**不改 DoD 迁就实现**：标「不通过」，写阻塞点，退回派单人（可能需要
   Contract Owner 定夺，别自己改公共接口）。
5. 证据贴原文，含报错。只贴最后一行 `passed` 不算证据 —— 中间被 skip 掉的用例会消失。

## 1 · 结论总表

| # | 完成定义（DoD） | 结论 | 证据 | 记录人 |
|---|---|---|---|---|
| 1 | 纯 Python 包可 `pip install -e .`、可 `import cyrene_mind`、不依赖 AstrBot | 通过 | §2 | Trae |
| 2 | Memory / Event / Profile 三组能力都有 Port 与可用 Fake（Profile 走 `get_profile()`） | 通过 | §3 | Trae |
| 3 | `record` / `recall` / `get_profile` 有单元测试，且只用 Fake | 通过 | §4 | Trae |
| 4 | 写入幂等、错误分类、来源追踪三条约束有测试证明 | 通过（附条件，见 §8.1） | §5 | Trae |
| 5 | AstrBot Adapter 跑 Shadow Mode（只比对不接管），旧插件独立运行且可回滚 | 通过（宿主补证，见 §9） | §6 + §7 + §9 | Trae / 验收方 |

## 2 · DoD 1 · 纯 Python 包

**要证什么**：装得上、导得进、不把宿主拖进来。这条必须在**没有 AstrBot 的干净环境**里验，
在宿主上验只会证明「宿主碰巧有依赖」。

**证据从哪来**：干净容器 / 新虚拟环境里的安装与导入输出；`pip show` 的 `Requires` 一栏；
源码里对宿主 SDK 的引用计数。

**命令**：

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -c "import cyrene_mind, sys; print(cyrene_mind.__version__, 'astrbot_loaded=', 'astrbot' in sys.modules)"
pip show cyrene-mind | sed -n '1,8p'                    # Requires 必须为空
grep -rn "astrbot" src/ || echo "src/ 无 astrbot 引用"
```

**通过标准**：

- `pip install -e ".[dev]"` 退出码 0，无编译告警级错误；
- 版本号与 `pyproject.toml` 一致（0.1.0），`astrbot_loaded= False`；
- `Requires:` 为空（零运行时依赖），`[dev]` 里的 pytest/ruff/mypy 不进运行时；
- `src/` 内没有 `astrbot` 字样的引用（README 注释不算，代码引用才算）。

**实测记录**：

```text
$ python3.12 -m venv .venv && . .venv/bin/activate
$ pip install -e ".[dev]"
Successfully built cyrene-mind
Successfully installed cyrene-mind-0.1.0 ...

$ python -c "import cyrene_mind, sys; print(cyrene_mind.__version__, 'astrbot_loaded=', 'astrbot' in sys.modules)"
0.1.0 astrbot_loaded= False

$ pip show cyrene-mind
Name: cyrene-mind
Version: 0.1.0
Summary: Model- and host-independent identity and memory core
...
Location: /workspace/wt-s2-05b/.venv/lib/python3.12/site-packages
Editable project location: /workspace/wt-s2-05b
Requires:
Required-by:

$ grep -rnE "^[[:space:]]*(import|from)[[:space:]]+astrbot" src/ --include='*.py'
src/ 没有 import astrbot
```

**说明（诚实标注）**：`grep -rn "astrbot" src/` 会命中 `adapters/astrbot_mapping.py`、
`adapters/astrbot_shadow.py` 的**文件名与字符串常量**（如 `SOURCE_SYSTEM = "astrbot"`），
但那只是命名与取值，不是宿主 SDK 依赖；按上一条命令验证，源码里没有任何
`import astrbot` / `from astrbot ...`，`Requires` 为空。DoD 的实质（不依赖宿主）成立。

**结论**：通过

## 3 · DoD 2 · 三组能力的 Port 与 Fake

**要证什么**：Memory / Event / Profile 三组都有 Port，且 Fake 能真正工作；Profile 不另起
Repository（按契约 v1，`get_profile()` 属于 `MemoryRepository`）。

**证据从哪来**：`application/ports.py` 的方法清单；`adapters/fakes.py` 能被导入并跑通；
`test_fakes.py` 的输出；`ProfileRepository` 不存在于源码。

**命令**：

```bash
python -c "from cyrene_mind.application.ports import MemoryRepository as M; \
print(sorted(n for n in dir(M) if not n.startswith('_')))"
python -c "from cyrene_mind.adapters.fakes import FakeMemoryRepository, FakeEventRepository; print('fakes ok')"
pytest -q tests/test_fakes.py
pytest -q tests/test_fakes.py -k "profile"
grep -rn "ProfileRepository" src/ tests/ || echo "没有独立 ProfileRepository（符合契约 v1）"
```

**通过标准**：

- `MemoryRepository` 暴露 `save_memory` / `recall` / `get_profile` 三个方法，一个不少；
- `FakeMemoryRepository` 覆盖三种 get_profile 状态：未预置返回 `None`、预置后原样返回、
  预置的快照 `version` / `updated_at` 不被改写；
- `test_fakes.py` 全绿且 0 skipped；
- 源码与测试里都搜不到 `ProfileRepository`。

**实测记录**：

```text
$ python -c "from cyrene_mind.application.ports import MemoryRepository as M; print(sorted(n for n in dir(M) if not n.startswith('_')))"
['get_profile', 'recall', 'save_memory']

$ python -c "from cyrene_mind.adapters.fakes import FakeMemoryRepository, FakeEventRepository; print('fakes ok')"
fakes ok

$ pytest -o addopts= -q tests/test_fakes.py
...............                                                          [100%]
15 passed in 0.03s

$ pytest -o addopts= -q tests/test_fakes.py -k profile
..                                                                       [100%]
2 passed, 13 deselected in 0.03s

$ grep -rn "ProfileRepository" src/ tests/
没有独立 ProfileRepository（符合契约 v1）
```

**结论**：通过

## 4 · DoD 3 · 三条路径有单元测试（只用 Fake）

**要证什么**：`record` / `recall` / `get_profile` 都有单元测试，而且测试不碰真实库。
这也是 `tests/test_integration.py` 的 skip 必须清零的那一关。

**证据从哪来**：`pytest -q --durations` 输出的用例数；`-rs` 里的 skipped 计数（必须 0）；
测试源码里有没有真实存储客户端。

**命令**：

```bash
pytest -q tests/test_service.py
pytest -q tests/test_integration.py -rs          # 必须 0 skipped、0 failed
pytest -q --durations=5
grep -rnE "sqlite3|psycopg|redis|pymysql" tests/ || echo "测试不碰真实库"
```

**通过标准**：

- `tests/test_service.py` 与 `tests/test_integration.py` 全绿，`-rs` 里 **skipped 为 0**；
- 三条路径各有独立用例，失败信息能指出断在哪一条（不是一条大用例包住全部）；
- 测试目录里没有真实存储客户端，也没有指向生产库路径的常量。

**实测记录**：

```text
$ pytest -o addopts= -q tests/test_service.py
............                                                             [100%]
12 passed in 0.05s

$ pytest -o addopts= -q tests/test_integration.py -rs
.................                                                        [100%]
17 passed in 0.08s

$ pytest -o addopts= -q -rs          # 全仓库
........................................................................ [ 68%]
.................................                                        [100%]
105 passed in 0.15s

$ pytest -o addopts= -q --durations=5
105 passed in 0.15s
（slowest 5 durations 均 < 0.005s，pytest 隐藏）

$ grep -rnE "sqlite3|psycopg|redis|pymysql" tests/
测试不碰真实库
```

`tests/test_integration.py` 由 11 个原骨架用例（含参数化共 14 条 skipped）+ 3 条新增用例
组成，共 17 条，全部为真断言、0 skipped。三条主路径分别有独立用例：
`test_record_recall_profile_roundtrip`（贯通）、`test_recall_*`（召回边界）、
`test_get_profile_missing_raises_not_found`（Profile 缺失）。

**结论**：通过

## 5 · DoD 4 · 三条基础约束

**要证什么**：写入幂等、错误分类、来源追踪 —— 每一条都要有**反例**，只有正例等于没测。

**证据从哪来**：`test_contracts.py`（错误模型与不变量）+ `test_service.py`（组合幂等与
半完成重试）+ `test_integration.py` 的 `source_refs` 断言。

**命令**：

```bash
pytest -q tests/test_contracts.py
pytest -q -k "idempot or conflict or source_ref or partial"
pytest -q -k "conflict" -v                        # 反例单独看一眼，别被汇总吞掉
```

**通过标准**：

- 幂等：同 key 同载荷提交两次只落一份；同 key 换载荷抛 `Conflict`，且**没有**留下第二份载荷
  （冲突后召回仍只有第一份）；
- 错误分类：六类错误的 `code` 与 `retryable` 固定；`record` 半完成时 `StorageError.partial`
  写明 `completed=["event"]` / `pending=["memory"]` / 原 `idempotency_key`；用同 key 重试后两侧一致；
- 来源追踪：每条召回命中 `source_refs` 非空，且能指回写入时的 `SourceRef`。

**实测记录**：

```text
$ pytest -o addopts= -q tests/test_contracts.py
.................                                                        [100%]
17 passed in 0.03s

$ pytest -o addopts= -q -k "idempot or conflict or source_ref or partial"
..................                                                       [100%]
18 passed, 87 deselected in 0.12s

$ pytest -o addopts= -k "conflict" -v
tests/test_contracts.py::test_error_class_has_fixed_code_and_retryable[Conflict-conflict-False] PASSED
tests/test_fakes.py::test_save_memory_raises_conflict_for_same_key_with_different_payload PASSED
tests/test_fakes.py::test_append_event_raises_conflict_for_same_key_with_different_payload PASSED
tests/test_integration.py::test_same_key_with_different_payload_raises_conflict PASSED
tests/test_integration.py::test_service_does_not_detect_conflict_without_store_support PASSED
tests/test_service.py::test_record_same_key_different_memory_raises_conflict_without_half_write PASSED
tests/test_service.py::test_record_same_key_different_event_raises_conflict PASSED
======================= 7 passed, 98 deselected in 0.11s =======================
```

- 写入幂等：`test_repeated_idempotency_key_is_idempotent`（同 key 同载荷只落一份）+
  `test_same_key_with_different_payload_raises_conflict`（同 key 换载荷 Conflict、无半写、
  key 不被烧掉）+ `test_service.py` 的跨 Event/Memory 反例，以及半完成重试收敛用例。
- 错误分类：`test_contracts.py` 锁定六类错误的 `code` / `retryable`；`test_service.py`
  断言 `StorageError.partial == {"completed": ["event"], "pending": ["memory"], ...}`。
- 来源追踪：`test_record_recall_profile_roundtrip` 与
  `test_recall_hit_without_source_refs_is_not_output` 覆盖「命中带 source_refs」与
  「缺 source_refs 不输出、计入 dropped」两侧。

**附条件**：组合幂等目前由 `FakeMemoryRepository` / `FakeEventRepository` 的 key+载荷
比对兜底，`MemoryApplicationService` 自身没有独立判重能力。补强用例
`test_service_does_not_detect_conflict_without_store_support` 已证明这一点，详见 §8.1。

**结论**：通过（附条件；缺口记录在 §8.1，未据此放低 DoD）

## 6 · DoD 5 · Shadow Mode 接入与隔离

**要证什么**：Adapter 能挂上 Core 跑 shadow（只比对、不接管、不落库），旧插件照常独立运行。
注意这条**不能**只靠 pytest 证 —— 宿主行为要看日志与库文件。

**证据从哪来**：shadow 开关的默认值；shadow 期间的比对日志；生产库文件在 shadow 期间无新增；
旧插件日志仍有 `[Cyrene Memory]` 活动；`tools/s2_rollback_check.sh` 的 D 段全 OK。

**命令**：

```bash
bash tools/s2_rollback_check.sh --expect-plugin-head ＜回滚基线 commit＞; echo "exit=$?"   # 期望 0
pytest -q
git -C /root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory status --porcelain   # 期望空
tail -n 300 /var/log/astrbot/astrbot.log | grep -c "\[Cyrene Memory\]"                   # 期望 > 0
```

**通过标准**：

- 回滚核对脚本 `exit=0`（`1` 是风险，`2` 是未取证，都不能记通过）；
- shadow 开启期间：有比对日志、**没有**新记忆落库（库文件 mtime 与行数不变）、
  聊天回复仍由旧插件产生（回复内容里没有 Core 的痕迹）；
- 关掉 shadow 后旧插件回复照常，重启前后日志连续；
- 旧插件仓库 `status --porcelain` 为空，`HEAD` 等于验收基线。

**实测记录（本机可取证部分）**：

```text
$ pytest -o addopts= -q tests/test_astrbot_shadow.py tests/test_astrbot_mapping.py
..........................................                               [100%]
42 passed in 0.07s

shadow 逻辑用例覆盖：映射后可召回、三阶段异常隔离、差异记录可 JSON 序列化、
缺 source_refs 的命中被丢弃、默认关闭、disable() 后不再比对、旧链路异常不被吞。

$ bash tools/s2_rollback_check.sh
── D · Core 侧退路（关 shadow → 旧插件照常，STAGE2_PLAN §4.5）
[ OK ] D1 找到 shadow 相关实现
[ OK ] D2 shadow 未见默认开启的赋值（默认应为关闭）
[ OK ] D3 shadow 路径未见 save_memory / append_event 调用（不落库）
[ OK ] D4 Core 装在插件目录之外
[SKIP] D5 旧插件依赖清单不可读，跳过
```

**实测记录（宿主侧：未取证）**：

```text
$ ls -ld /root/astrbot-data /root/backups /var/log/astrbot
ls: cannot access '/root/astrbot-data': No such file or directory
ls: cannot access '/root/backups': No such file or directory
ls: cannot access '/var/log/astrbot': No such file or directory
```

本机是 CI 沙箱，不是 AstrBot 宿主：没有旧插件目录、没有 AstrBot 进程、没有宿主日志与备份，
因此以下四项**无法在本机取证**（不是通过，也不是失败）：

| 核对点 | 状态 | 原因 / 宿主补跑方式 |
|---|---|---|
| 旧插件 `git status` 为空、HEAD 与基线一致 | 未取证 | 本机无 `/root/astrbot-data`；宿主上执行 `git -C <plugin> status --porcelain` 与 `rev-parse --short HEAD` |
| shadow 期间无新记忆落库 | 未取证 | 本机无生产库文件；宿主上比对库文件 mtime/行数 |
| 旧插件日志 `[Cyrene Memory]` 持续活动 | 未取证 | 本机无 `/var/log/astrbot`；宿主上 `grep -c` |
| 真机换包/回退演练 | 未取证 | 需停服窗口 + 人工批准（AGENT_RULES 9.2），本任务不做 |

**结论**：未取证（纯逻辑与 Core 侧退路已验；宿主运行态缺失，不能记通过）

## 7 · 回滚验证

回滚的目标不是「把 Core 修好」，是**让旧插件一个人照常干活**。顺序与判据都由
`tools/s2_rollback_check.sh` 的 E 段打印，本报告只记录结果。

```bash
bash tools/s2_rollback_check.sh; echo "exit=$?"
```

| 退出码 | 含义 | 能不能记「通过」 |
|---:|---|---|
| 0 | 全部核对通过 | 能 |
| 1 | 发现风险（插件被动过 / shadow 默认开 / Core 装进插件目录 / 无备份） | 不能，先处理风险 |
| 2 | 有核对点未取证（本机无插件目录、无 AstrBot 进程、S2-04 未合入） | 不能，去宿主补跑 |

**六步与每步判据**：

| # | 动作 | 核对点 | 判据 |
|---:|---|---|---|
| 1 | 冻结现场 | 旧插件 HEAD、Core 分支/commit、确认没人正在改 | A/B 段全绿 |
| 2 | 关 shadow，不停旧插件 | 开关置 `false`（或卸载 cyrene 插件） | 回复由旧插件产生，Core 不再比对、不写库 |
| 3 | 确认旧插件照常 | 进程存活、日志活动增长、无 `ImportError` | `[Cyrene Memory]` 计数持续增长 |
| 4 | 兜底换包 | 只在第 3 步失败时做：用备份覆盖 + `compileall` + 重启 | 包内 HEAD 与文件名一致；**不可逆动作，按 AGENT_RULES 9.2 需人工批准** |
| 5 | 回滚后复查 | `git -C <plugin> status` 为空、HEAD 与第 1 步一致 | 无残留改动 |
| 6 | 留证 | 把 A–D 段输出原文贴进本节 | 有命令、有输出、有时间 |

**实测记录**：

```text
$ bash tools/s2_rollback_check.sh; echo "exit=$?"
=== S2-05 回滚核对 · 只读 ===
仓库    : /workspace/wt-s2-05b
旧插件  : /root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory
备份目录: /root/backups

── A · 旧插件目录（回滚的底，全程只读）
[SKIP] A1 旧插件目录不存在：/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory
       本机不是宿主环境，或插件已卸载。请在目标机重跑，或用 --plugin-dir 指定。

── B · 旧插件未被改动（改了就没有「照常运行」可言）
[SKIP] B1–B5 跳过：A 段未就绪，改动状态无法核对

── C · 旧插件运行态（回退的验收判据是它还在干活）
[SKIP] C1 本机没有 AstrBot 进程，运行态无法取证

── D · Core 侧退路（关 shadow → 旧插件照常，STAGE2_PLAN §4.5）
[ OK ] D1 找到 shadow 相关实现
       /workspace/wt-s2-05b/src/cyrene_mind/adapters/astrbot_shadow.py
[ OK ] D2 shadow 未见默认开启的赋值（默认应为关闭）
[ OK ] D3 shadow 路径未见 save_memory / append_event 调用（不落库）
[ OK ] D4 Core 装在插件目录之外：/workspace/wt-s2-05b/src/cyrene_mind/__init__.py
[SKIP] D5 旧插件依赖清单不可读，跳过

── 汇总
通过 4 · 风险 0 · 未取证 4
退出码 2：4 项未取证，未取证不算通过；在宿主环境补齐后重跑。
exit=2
```

**未取证项与原因（逐条写清，按派发单要求）**：

1. **A1 / B1–B5（旧插件目录与改动状态）**：本机无 `/root/astrbot-data`。旧插件是否被改动、
   是否有可用备份，只能在宿主上核对。宿主命令：
   `bash tools/s2_rollback_check.sh --plugin-dir <实际路径> --expect-plugin-head <回滚基线>`。
2. **C1（旧插件运行态）**：本机无 AstrBot 进程与 `/var/log/astrbot/astrbot.log`。宿主上执行
   `pgrep -af 'astrbot run'` 与 `grep -c '\[Cyrene Memory\]' /var/log/astrbot/astrbot.log`。
3. **D5（旧插件依赖清单）**：依赖清单在旧插件目录内，A1 未就绪时无法读取；随 A1 一起在宿主补跑。

D 段（Core 侧退路）已通过：shadow 默认关闭、shadow 路径不调用任何写库方法、Core 安装在插件
目录之外。即「关 shadow 即回到旧插件」这条退路在代码层面成立，缺的只是宿主实机复核。

**结论**：未取证（exit=2；D 段通过，A/B/C/D5 因非宿主环境无法取证）

## 8 · 已知不足

如实写，不美化。**未覆盖项比已覆盖项更值得写**：前者决定下一阶段从哪开始。

| # | 未覆盖 / 不足 | 事实 | 影响 | 为什么不在这轮修 | 接手 | 记录日期 |
|---:|---|---|---|---|---|---|
| 1 | service 层没有独立的组合幂等判断 | 见 §8.1 | 生产 Adapter 若不按 key 比对载荷，同 key 换载荷会被静默去重，不报 `Conflict` | 派发单禁止改 `src/cyrene_mind/**`；冻结 Ports 没有「按 key 反查载荷」能力 | Contract Owner / S2-03 修订 | 2026-12-04 |
| 2 | 宿主运行态四项未取证 | 本机无旧插件目录、无 AstrBot 进程、无宿主日志/备份 | DoD 5 只能记「未取证」；旧插件独立运行与回滚未实机证明 | 本任务运行在 CI 沙箱，非宿主 | 派单人安排在宿主补跑 §6 / §7 | 2026-12-04 |
| 3 | Shadow 只在单一 AstrBot 版本上做过逻辑验证 | 42 条映射/Shadow 单测，未接真实宿主回调 | 宿主升级后行为未知（属 Stage 3 第二宿主议题） | 真实宿主联调不在本任务范围（S2-04b 交付说明已声明） | Stage 3 | 2026-12-04 |
| 4 | 双写一致性靠「同 key 重试收敛」，无跨存储事务 | 进程在 Event 与 Memory 两写之间被杀会留半完成状态 | 需按 `StorageError.partial` 重试收敛，调用方必须传原 key | 冻结契约明确不做跨存储事务 | Stage 3 / 契约 Owner | 2026-12-04 |
| 5 | 超长内容只验到 20 万字符 | `test_long_content_roundtrip_is_not_truncated` | 更大规模未测；截断策略本身不属 Stage 2 | 非本阶段范围 | Stage 3 | 2026-12-04 |
| 6 | 时间校验只覆盖 naive 与 `+08:00` | 参数化用例仅两种非 UTC 形态 | 其他偏移未逐一验 | 非本阶段范围 | 后续补测 | 2026-12-04 |
| 7 | 真机换包演练未做 | 第 4 步只有「备份包完整」这一层证据（且本机无备份可查） | 换包回退的不可逆动作未验证 | 需停服窗口 + 人工批准 | 派单人 | 2026-12-04 |
| 8 | 历史数据迁移、双库合并未覆盖 | Stage 2 明确不做 | Stage 3 议题 | 非本阶段范围 | Stage 3 | 2026-12-04 |

候选清单（按实际发生勾选，**没发生的划掉，别整段复制凑数**）：

- [x] shadow 只在单一 AstrBot 版本上验证过，宿主升级后行为未知（属 Stage 3 第二宿主议题）
- [x] 双写一致性靠「同 key 重试收敛」，没有跨存储事务；进程在两写之间被杀会留半完成状态
- [x] 超长内容只验到 20 万字符（`tests/test_integration.py::test_long_content_roundtrip_is_not_truncated`），
      更大规模未测；截断策略本身不属 Stage 2
- [x] 时间校验只覆盖 naive 与 `+08:00` 两种非 UTC 形态，其他偏移未逐一验
- [x] 真机换包演练未做（需停服窗口 + 人工批准），第 4 步只有「备份包完整」这一层证据
- [x] 生产库只读比对，未做「写入后读回」验证（Stage 2 明确不写生产库）
- [x] 历史数据迁移、双库合并未覆盖（Stage 3）
- [ ] 旧遗留项：Web API 四个接口的权限与 HTTP 方法仍未验（见 `docs/deliveries/21_验收补测_Embedding与回滚_20261201.md`）

### 8.1 · service 层 Conflict 补强前后差异（必读）

**补强前**：`tests/test_integration.py::test_same_key_with_different_payload_raises_conflict`
与 `tests/test_service.py` 的 Conflict 用例，用的都是 `adapters/fakes.py` 的 Fake 仓库。
Fake 在「同 key、载荷不同」时自己抛 `Conflict`，所以测试全绿，但**分不清**这次 `Conflict`
是 `MemoryApplicationService` 判的还是仓储判的——service 层有没有判重被 Fake 掩盖了。

**补强做法**：新增 `tests/support_repos.py`，提供
`DedupOnlyMemoryRepository` / `DedupOnlyEventRepository`：只按 `idempotency_key` 去重，
**从不比较载荷**。用它们构造 `MemoryApplicationService`，执行
`test_service_does_not_detect_conflict_without_store_support`：

```text
service.record(first,  event, key="idem-stub")   # 落 m-1
service.record(second, event, key="idem-stub")   # 期望 Conflict；实际静默返回
召回结果 == [m-1]，SECOND_CONTENT 未写入、也未报错
```

**补强结论**：该用例**通过**，证明的是「service 自己不会拦同 key 换载荷」，而不是
「service 会拦」。也就是说：

- 组合幂等（STAGE2_PLAN §4.4 决策 2）在**端到端行为**上成立，但成立的原因是两个
  Repository 都遵守「按 key 比对载荷」的语义，不是 service 层有独立判断。
- 这正是 S2-03 交付说明「未解决问题」第 2 条承认的限制：冻结 Ports 没有按 key 反查载荷
  的能力，服务层无法自行计算 Event + Memory 的联合指纹。
- **补强后新增的认知**：之前只有「Fake 会抛 Conflict」这一层证据；现在明确知道
  service 不具判重能力，生产 Adapter 一旦不遵守该语义，组合幂等会失效。

该用例的 docstring 已注明：若以后契约补齐独立判重，应把断言改为「抛 `Conflict`」。
本任务不允许改 `src/cyrene_mind/**`，故此处只记录、不修复。

## 9 · 附：一句话速查

```bash
python3.12 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
pytest -q -rs                                         # 0 skipped；本次 105 passed / 0 skipped
pytest -q tests/test_integration.py -rs                # DoD 3 的关口：17 passed / 0 skipped
ruff check .                                          # All checks passed!
mypy src                                              # Success: no issues found in 12 source files
bash tools/s2_rollback_check.sh; echo "exit=$?"        # DoD 5 的关口：本机 exit=2（宿主侧未取证）
```

## 9 · 宿主补证（2026-12-04 08:35，验收方在真机执行）

沙箱里「宿主运行态」四项取证不到，本节由验收方在真机补齐，命令与结论如下。

**命令**

```
bash tools/s2_rollback_check.sh --expect-plugin-head 964036e
```

**结论**

```
── 汇总
通过 13 · 风险 0 · 未取证 0
退出码 0：全部核对通过。
```

**关键证据**

· A1/A2 旧插件是 git 仓库，HEAD=`964036e`，与回滚基线一致
· B1 已跟踪文件无改动；B3 插件代码不 import `cyrene_mind`；B4 插件目录无 Core 副本
· B5 有可用备份包 `/root/backups/cyrene_plugin_964036e_133657.tgz`（308K，2026-12-03 13:36）
· C1 AstrBot 进程存活（screen 会话，日志活动量 4436）
· D2 shadow 未默认开启；D3 shadow 路径无 `save_memory` / `append_event`（不落库）
· D4 Core 装在插件目录之外；D5 旧插件依赖清单里没有 `cyrene-mind`

据此把 DoD 5 从「未取证」改为「通过」。§8.2 里「宿主运行态四项未取证」相应失效，
但「真机换包演练」（§8 第 7 条）仍未做——那一步是不可逆动作，需要停服窗口与人工批准，保留为未完成项。
