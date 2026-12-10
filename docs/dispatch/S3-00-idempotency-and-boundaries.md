# 派发单 · S3-00 还债：service 层组合幂等 + 边界守卫

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`0e5836c`
> 你的分支：`s3/00-idempotency-and-boundaries`　worktree：`../wt-s3-00`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-00 -b s3/00-idempotency-and-boundaries 0e5836c
cd ../wt-s3-00
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志、文件。

## 1 · 背景（先读这两处）

· `docs/STAGE2_ACCEPTANCE.md` §8.1 与 §8 第 1 条：service 层没有独立的组合幂等判断
· `tests/support_repos.py`：已有的「只去重、不查载荷」仓库桩，S2-05b 用它证明了缺口

结论是：同 key 换载荷时，能不能抛 `Conflict` 完全取决于 Repository 实现。换一个不检查载荷的适配器，就会静默去重。

## 2 · 你要做什么

1 让 service 自己守住组合幂等（**不改 Ports 签名**）
　· `record()` 在写入前先判断：该 `idempotency_key` 是否已绑定过一组载荷
　· 已绑定且载荷一致 → 幂等返回；已绑定但载荷不同 → 抛 `Conflict`
　· 判断依据只能来自现有 Port 能力（如 `get_event`）或 service 内部记录，不得新增 Port 方法
　· 若判断必须依赖尚不存在的能力，停下来提案，不要自己加
2 把 S2-05b 的桩用例从「证明缺口存在」改成「证明缺已被补上」：用同一个不检查载荷的桩，断言 service 会抛 `Conflict`
3 新增 `tests/test_boundaries.py`：边界守卫
　· 扫描 `src/cyrene_mind/` 所有 import，禁止出现 `mem0` / `letta` / `llmlingua` / `langgraph` / `graphiti`
　· 断言 `pyproject.toml` 的 `dependencies` 为空（运行时零依赖）
　· 断言 `src/` 下没有对 `astrbot` 的直接 import

## 3 · 允许改的路径

- `src/cyrene_mind/application/service.py`
- `tests/test_service.py`
- `tests/test_integration.py`（仅改动涉及 service 层幂等的用例）
- `tests/test_boundaries.py`（新建）
- `docs/deliveries/S3-00-交付说明.md`

## 4 · 禁止改的路径

- `errors.py`、`domain/models.py`、`application/ports.py`
- `adapters/fakes.py`、`tests/support_repos.py`、`tests/conftest.py`
- 其他测试文件、生产库、运行中的插件目录
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
```

必须覆盖：同 key 同载荷幂等、同 key 异载荷抛 Conflict（用不检查载荷的桩）、不同 key 互不影响、
边界守卫能拦住一个故意加进来的 `import mem0`（自己临时加一行验证，验完删掉）。

## 6 · 交付

必须真推：`git push -u origin s3/00-idempotency-and-boundaries`，并把 `git ls-remote` 输出贴进交付说明。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交。
最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
