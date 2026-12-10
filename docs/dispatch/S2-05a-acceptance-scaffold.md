# 派发单 · S2-05a 验收骨架与回滚脚本

> 自包含派发单：拿到就能开工，不需要问背景。
> 仓库：Cyrene-Mind（私有）　基准 Commit：`bb36e32`
> 你的分支：`s2/05a-acceptance-scaffold`　你的 worktree：`../wt-s2-05a`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s2-05a -b s2/05a-acceptance-scaffold bb36e32
cd ../wt-s2-05a
```

`<GITEE_TOKEN>` 由派单人单独提供，不要写进提交、日志或任何文件。
环境：Python 3.12；包本体零运行时依赖，开发工具走 `pip install -e ".[dev]"`。

## 1 · 并行约定（重要）

现在同时开工的有三份，文件归属是切开的。你**只碰自己那几行路径**，别人的文件只读。
你不需要等别人，也不需要替别人做决定；发现别人的接口不够用，写进交付说明，不自己改。
## 2 · 你要做什么

先把"怎么验收"准备好，不验收还不存在的东西。产出三样：

1 `tests/test_integration.py`：端到端用例骨架
　每条用例写好意图与断言位置，暂时 `@pytest.mark.skip(reason="等待 S2-03/S2-04 合入")`。
　必须覆盖：record → recall → get_profile 贯通、空查询、超长内容、重复 idempotency_key、时间非 UTC、confidence 越界、
　同 key 换载荷抛 Conflict。
2 `docs/STAGE2_ACCEPTANCE.md`：验收报告模板
　按 STAGE2_PLAN 的 DoD 五条各留一节，每节写"证据从哪来、命令是什么、通过标准是什么"；
　另起一节「已知不足」，留给最后如实填写。
3 `tools/s2_rollback_check.sh`：回滚核对脚本
　只做检查不做事：确认旧插件目录未被改动、确认 Core 出问题时的回退路径（关 shadow → 旧插件照常），
　把每步要核对的点打印出来并返回非零表示有风险。

## 3 · 允许改的路径

- `tests/test_integration.py`（新建）
- `docs/STAGE2_ACCEPTANCE.md`（新建）
- `tools/s2_rollback_check.sh`（新建）

## 4 · 禁止改的路径

- `src/cyrene_mind/**` 全部（实现还没到）
- `tests/test_contracts.py`、`tests/test_domain_models.py`（只读）
- `adapters/**`、`tests/conftest.py`、`tests/test_fakes.py`、`tests/test_astrbot_mapping.py`
- 运行中的插件目录 —— 全程只读
- `main` 分支

## 5 · 验收

```
pytest -q            # 骨架应全部 skip，不能有 error
bash tools/s2_rollback_check.sh; echo "exit=$?"
ruff check .
```

## 6 · 交付

> 交付说明必须写成文件：`docs/deliveries/<任务号>-交付说明.md`，随分支提交，不要只在会话里口述。
> 文件里写六节：提交哈希与分支、变更文件清单、验收命令与输出、未解决问题、回滚说明、与派发单的差异。


提交到 `s2/05a-acceptance-scaffold`，不合并、不推 main。交回来：提交哈希、文件清单、命令输出、未解决问题与回滚说明。
提交信息格式：`test(acceptance): 端到端骨架与回滚核对脚本`。

注意：骨架里的 skip 理由要写清"等哪个任务"，验收时才不会把 skip 当成通过。
