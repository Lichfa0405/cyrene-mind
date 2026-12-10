# 派发单 · S2-03 核心用例 record / recall / get_profile

> 自包含派发单：拿到就能开工，不需要问背景。
> 仓库：Cyrene-Mind（私有）　基准 Commit：`f9a25e7`
> 你的分支：`s2/03-core-use-cases`　你的 worktree：`../wt-s2-03`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s2-03 -b s2/03-core-use-cases f9a25e7
cd ../wt-s2-03
```

`<GITEE_TOKEN>` 由派单人单独提供，不要写进提交、日志或任何文件。
环境：Python 3.12；`pip install -e ".[dev]"` 装开发工具，包本体零运行时依赖。

## 1 · 并行约定

同时开工的还有一份，文件归属是切开的。你只碰自己那几行路径，别人的文件只读；
发现别人接口不够用，写进交付说明，不自己改。

## 2 · 你要做什么

把三条主路径跑通，并把失败语义定死。只改 `application/service.py` 与它的测试。

1 `record()` 顺序与失败语义（第一版定死为「重试收敛」，不引入跨存储事务、不改 Ports 签名）
　· 顺序：先 `append_event`，再 `save_memory`
　· Memory 写入失败：抛 `StorageError`，带
　　`partial={"completed":["event"],"pending":["memory"],"idempotency_key":key}`
　· 恢复：调用方用**同一个 `idempotency_key`** 重试；Event 侧幂等去重，Memory 侧补写
　· 物理删除已写事件不在本阶段范围；不允许静默半成功
2 组合幂等（ADR-0002 裁决一第 8 条）
　· 同 key 必须对应同一组 Event + Memory 载荷
　· 同 key 载荷不同 → 抛 `Conflict`，**不允许**出现「Event 去重成功、Memory 补写进另一份内容」
3 `recall()`：`kinds` 过滤、`limit` 约束、按 score 降序、空结果返回空元组而非 None
4 `get_profile()`：Port 返回 `ProfileSnapshot | None`，服务层把 `None` 转成 `NotFound` 抛出，存在时原样返回
5 所有异常只用 `cyrene_mind.errors` 的六类，不抛裸 Exception

可直接用已合入的 `adapters/fakes.py`（含 `fail_next_save()` 失败注入）与 `tests/conftest.py` 工厂。

## 3 · 允许改的路径

- `src/cyrene_mind/application/service.py`
- `tests/test_service.py`（新建）
- `docs/deliveries/S2-03-交付说明.md`（新建）

## 4 · 禁止改的路径

- `errors.py`、`domain/models.py`、`application/ports.py`
- `adapters/fakes.py`、`tests/conftest.py`（需要扩展先提案）
- `tests/test_contracts.py`、`tests/test_fakes.py`、`tests/test_astrbot_mapping.py`、`tests/test_integration.py`
- 运行中的插件目录 —— 全程只读
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q
ruff check .
mypy src
```

必须覆盖：正常 record、幂等重复 record、Memory 写入失败后用同 key 重试至两边一致、
同 key 换 Memory 内容 → `Conflict` 且无半写、recall 空结果、recall 过滤与 limit、profile 不存在抛 NotFound。

## 6 · 交付（必须落成文件）

写 `docs/deliveries/S2-03-交付说明.md`，随分支提交，六节：
提交哈希与分支 / 变更文件清单 / 验收命令与完整输出 / 未解决问题 /
回滚说明 / 与派发单的差异。

最后一条消息只报三行：分支名、提交哈希、交付说明路径。
提交信息格式：`feat(core): record/recall/get_profile 与重试收敛语义`。
