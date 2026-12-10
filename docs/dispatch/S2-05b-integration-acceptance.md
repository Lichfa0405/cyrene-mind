# 派发单 · S2-05b 集成验收（把骨架填成真验收）

> 自包含派发单：拿到就能开工，不需要问背景。
> 仓库：Cyrene-Mind（私有）　基准 Commit：`843f7fb`
> 你的分支：`s2/05b-integration-acceptance`　你的 worktree：`../wt-s2-05b`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s2-05b -b s2/05b-integration-acceptance 843f7fb
cd ../wt-s2-05b
```

`<GITEE_TOKEN>` 由派单人单独提供，不要写进提交、日志或任何文件。

## 1 · 这一步的性质

S2-05a 已经把骨架、报告模板、回滚脚本准备好了。现在 Core 该有的都有了（错误模型、Fake、映射层、用例、Shadow），
本任务是**把 skip 全部填成真断言，然后诚实地出结论**——包括"没做到"的部分。

不要为了让报告好看去改 DoD，也不要去改别人的实现来迁就测试；发现问题写进报告。

## 2 · 你要做什么

1 把 `tests/test_integration.py` 里 13 处 skip 全部转成真用例（去掉 skip 标记，写实断言）
2 覆盖清单（每条都要有）
　· record → recall → get_profile 三条路径贯通
　· 空查询、超长内容、重复 idempotency_key、非 UTC 时间、confidence 越界
　· 同 key 换载荷 → `Conflict`，且不留半写
　· 缺 `source_refs` 的召回结果不输出（不变量第 7 条）
　· Shadow 关闭时不执行比对，且不影响旧链路
3 **补强项（必须做）**：service 层的组合幂等判断单独证明
　现在「同 key 换内容抛 Conflict」这条由 Fake 仓库抛，service 自己那层判断没有被独立验证。
　做法：新建 `tests/support_repos.py`，写一个**不会抛 Conflict 的仓库桩**（只做幂等去重、不检查载荷），
　用它构造 MemoryApplicationService，断言 service 自己会拦下同 key 不同载荷。
4 跑 `tools/s2_rollback_check.sh`，把两处「未取证」在宿主环境补齐或明确标为不可取证（写清原因）
5 按 `docs/STAGE2_ACCEPTANCE.md` 模板填最终结论：DoD 五条逐条给「通过 / 不通过 + 证据」，
　并如实填写「已知不足」一节（含 service 层 Conflict 补强前后的差异说明）

## 3 · 允许改的路径

- `tests/test_integration.py`
- `tests/support_repos.py`（新建）
- `docs/STAGE2_ACCEPTANCE.md`
- `tools/s2_rollback_check.sh`
- `docs/deliveries/S2-05b-交付说明.md`（新建）

## 4 · 禁止改的路径

- `src/cyrene_mind/**` 全部（发现问题只记录，不改）
- `tests/test_contracts.py`、`test_domain_models.py`、`test_fakes.py`、`test_astrbot_mapping.py`、`test_astrbot_shadow.py`、`test_service.py`
- `tests/conftest.py`
- 运行中的插件目录 `/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory` —— 全程只读
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 必须 0 skipped
ruff check .
mypy src
bash tools/s2_rollback_check.sh; echo "exit=$?"
```

`pytest -q -rs` 里出现任何 skipped 都算没做完；rollback 脚本退出码 0 或把未取证项写清原因。

## 6 · 交付（两条硬要求）

**一 · 必须真的推到远端。** 最后一步是

```
git push -u origin s2/05b-integration-acceptance
git ls-remote --heads origin s2/05b-integration-acceptance
```

把 `git ls-remote` 的输出原样贴进交付说明。**只报本地哈希不算交付**（前两单都在这上面返工过）。

**二 · 交付说明落成文件**：`docs/deliveries/S2-05b-交付说明.md`，单独一次 `docs(deliveries)` 提交；
文件里的哈希指向实现提交，不内嵌自身哈希。六节：提交哈希与分支 / 变更文件清单 / 验收命令与完整输出 /
未解决问题 / 回滚说明 / 与派发单的差异。

最后一条消息只报四行：分支名、实现提交哈希、`git ls-remote` 结果、交付说明路径。
