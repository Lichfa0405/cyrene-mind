# 派发单 · S2-00 契约补齐（Contract Owner）

> 这张单子是自包含的：拿到就能开工，不需要再问背景。
> 仓库：Cyrene-Mind（私有）
> 基准 Commit：`c23ec78`
> 你的分支：`s2/00-contract-completion`　你的 worktree：`../wt-s2-00`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s2-00 -b s2/00-contract-completion c23ec78
cd ../wt-s2-00
```

`<GITEE_TOKEN>` 由派单人单独提供，不要写进任何提交、日志或文件。

环境：Python 3.12。这个包应当**零运行时依赖**，不要为了图方便引入第三方库。

## 1 · 先读这三份（只读，别改）

- `docs/stages/stage-2/STAGE2_PLAN.md` —— 第二阶段的完成定义与非目标
- `docs/archive/tasks/README.md` —— 看板与通用约束
- `docs/archive/tasks/S2-00-contract-completion.md` —— 你的任务书，本单子的细则都以它为准

## 2 · 你要做什么

把契约 v1 里写了、代码里还没有的东西落地。三件事，按顺序做：

1 新建 `src/cyrene_mind/errors.py`
　`CyreneError(code, message, *, retryable=False, partial=None)` 作基类，
　六个子类：`ValidationError` / `NotFound` / `Conflict` / `ProviderUnavailable` / `PolicyDenied` / `StorageError`，
　每个子类固定 `code` 常量。`partial` 形如 `{"completed":["event"],"pending":["memory"],"idempotency_key":"..."}`，默认 None。

2 DTO 校验异常统一（已定的方案 A）
　`src/cyrene_mind/domain/models.py` 里所有校验失败从 `ValueError` 改成 `ValidationError`。
　**只许改异常类型**，字段名、字段顺序、语义、不变量一个都不动。

3 写契约测试 `tests/test_contracts.py`
　八条数据不变量每条至少一个 `pytest.raises(ValidationError)` 反例；
　六类错误的 code 与 retryable 各有用例；
　`StorageError(partial=...)` 能构造、能被断言。

顺便核验（只记录，不改）：五个 Protocol 的写方法是否都带 `idempotency_key`；
`get_profile()` 返回 `ProfileSnapshot | None`，服务层负责把 None 转 `NotFound`——这条写进 `docs/`，
至于 Ports 本身，**不要改**。

## 3 · 允许改的路径

- `src/cyrene_mind/errors.py`（新建）
- `src/cyrene_mind/domain/models.py`（只改异常类型）
- `tests/test_contracts.py`（新建）
- `tests/test_domain_models.py`（既有断言随异常类型同步）
- `docs/` 下与本任务相关的说明

## 4 · 禁止改的路径

- `src/cyrene_mind/application/ports.py` —— 要改必须先提案
- `src/cyrene_mind/application/service.py` —— 属 S2-03
- 运行中的插件目录 `/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory` —— 全程只读
- `main` 分支

## 5 · 验收（必须自己跑过再交）

```
pytest -q tests/test_contracts.py tests/test_domain_models.py
grep -c "ValueError" src/cyrene_mind/domain/models.py   # 必须是 0
```

## 6 · 交付

> 交付说明必须写成文件：`docs/deliveries/<任务号>-交付说明.md`，随分支提交，不要只在会话里口述。
> 文件里写六节：提交哈希与分支、变更文件清单、验收命令与输出、未解决问题、回滚说明、与派发单的差异。


提交到 `s2/00-contract-completion`，**不合并、不推 main**。交回来四样：

1 提交哈希与分支名
2 变更文件清单（对照第 3 节，越界即退回）
3 上面两条命令的完整输出
4 未解决问题 + 你怎么回滚这次提交

提交信息格式：`feat(contract): 错误模型与契约测试`，正文写清「改了什么、为什么、怎么验」。
