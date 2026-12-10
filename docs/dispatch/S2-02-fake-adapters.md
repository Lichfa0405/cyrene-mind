# 派发单 · S2-02 Fake Adapters

> 这张单子是自包含的：拿到就能开工，不需要再问背景。
> 仓库：Cyrene-Mind（私有）
> 基准 Commit：`dfdaa7d`
> 你的分支：`s2/02-fake-adapters`　你的 worktree：`../wt-s2-02`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s2-02 -b s2/02-fake-adapters dfdaa7d
cd ../wt-s2-02
```

`<GITEE_TOKEN>` 由派单人单独提供，不要写进任何提交、日志或文件。

环境：Python 3.12。这个包应当**零运行时依赖**，不要为了图方便引入第三方库。

## 1 · 先读这三份（只读，别改）

- `docs/stages/stage-2/STAGE2_PLAN.md` —— 第二阶段的完成定义与非目标
- `docs/archive/tasks/README.md` —— 看板与通用约束
- `docs/archive/tasks/S2-02-fake-adapters.md` —— 你的任务书，本单子的细则都以它为准

## 2 · 你要做什么

让 Core 能在没有任何真实存储的前提下被测试。四件事：

1 `src/cyrene_mind/adapters/fakes.py`（新建）
　`FakeMemoryRepository` / `FakeEventRepository`：实现 `application/ports.py` 里 Protocol 的全部方法。
　· 重复 `idempotency_key` 且载荷相同 → 不重复写入（幂等，ADR-0002 裁决一第 8 条）
　· 同 key 但载荷不同 → 抛 `Conflict`
　· **Profile 不单独建 Port**：按契约 v1，`get_profile()` 属于 `MemoryRepository`，由 `FakeMemoryRepository` 一并实现，
　　支持预置一个 `ProfileSnapshot`，未预置时返回 `None`
2 失败注入（只用于测试，**不进**正式 Protocol）
　· `fail_next_save(times=1)` / `fail_next_append(times=1)`：下一次（或 N 次）写操作抛 `StorageError`
　· 计数用完自动恢复，可重复设定；`reset_failures()` 重置
3 `FakeClock`：`now_utc()` 可注入固定时间
4 `tests/conftest.py`：`make_memory()` / `make_event()` 工厂 + `fake_clock` fixture
5 新建 `tests/test_fakes.py` 覆盖上面全部行为；所有 fake 只存内存，不落盘

可以直接引用 S2-00 已合入的东西：`cyrene_mind.errors` 的六类错误与 `PartialProgress`。

## 3 · 允许改的路径

- `src/cyrene_mind/adapters/fakes.py`（新建）
- `tests/conftest.py`（新建）
- `tests/test_fakes.py`（新建）

## 4 · 禁止改的路径

- `src/cyrene_mind/errors.py`、`domain/models.py`、`application/ports.py`、`application/service.py`
- `tests/test_domain_models.py`、`tests/test_contracts.py`（S2-00 的成果，只读）
- 运行中的插件目录 `/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory` —— 全程只读
- `main` 分支

## 5 · 验收（必须自己跑过再交）

```
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
ruff check .
mypy src
```

额外要求：`test_fakes.py` 必须让下面三种情况各有断言——幂等重复写入只落一份、同 key 换内容抛 `Conflict`、
`fail_next_save()` 后第一次抛 `StorageError` 且第二次成功。

## 6 · 交付

> 交付说明必须写成文件：`docs/deliveries/<任务号>-交付说明.md`，随分支提交，不要只在会话里口述。
> 文件里写六节：提交哈希与分支、变更文件清单、验收命令与输出、未解决问题、回滚说明、与派发单的差异。


提交到 `s2/02-fake-adapters`，**不合并、不推 main**。交回来四样：

1 提交哈希与分支名
2 变更文件清单（对照第 3 节）
3 上述四条命令的实测输出
4 未解决问题 + 回滚说明

提交信息格式：`feat(adapters): Fake repositories 与测试夹具`。

注意：本任务**不新增任何 Port 或 DTO 字段**。觉得确有必要，停下来提案。
