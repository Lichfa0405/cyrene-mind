# 派发单 · S3-01 记忆抽取入口（规则优先）

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`051a131`
> 你的分支：`s3/01-extraction-entry`　worktree：`../wt-s3-01`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-01 -b s3/01-extraction-entry 051a131
cd ../wt-s3-01
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 1 · 背景

现状：Core 只接受已经成形的 `MemoryRecord`，没有「从一段对话里认出什么是值得记的」这一层。
但 Stage 2 明确禁止「把每条聊天都当记忆」写进库，所以这一层必须有，且必须可解释。

## 2 · 你要做什么

新建 `src/cyrene_mind/application/extraction.py`，做一个**规则优先、LLM 可选**的抽取器。

1 **接口**
```python
class MemoryExtractor:
    def extract(self, event: EventEnvelope) -> tuple[MemoryRecord, ...]: ...
```
　· 输入一条 `EventEnvelope`，输出零到多条**候选** `MemoryRecord`（不是写入，只是候选）
　· 构造时可注入一个可选的 `llm_extract: Callable[[str], Sequence[dict]] | None`；
　　**默认 None，即纯规则**；注入与否不影响测试通过
2 **规则**（先做这几类，宁可少不可滥）
　· 明确的自述事实："我叫/我的…是/我在…/我住…"
　· 明确偏好："喜欢/不喜欢/讨厌/偏爱"
　· 明确计划与截止："明天…/下周三…/截止…"
　· 明确关系与身份："我妈/我室友/老师…"
　· 每条规则产生的候选必须带：`kind`、`content`、`importance`（0–1）、`source_refs`（指向该 event）
3 **反例必须挡住**（测试要覆盖）
　· 纯寒暄（"在吗""好的""哈哈哈"）→ 0 条
　· 疑问句（"你吃饭了吗"）→ 0 条
　· 引用他人 / 假设语气（"如果我是…"）→ 0 条
　· 助手自己的话（role != user）→ 0 条
4 **可解释**：每个候选附带触发它的规则名（放在 `explanation` 或元数据里），便于事后审计
5 **确定性**：同一输入必须产出同一输出，不得依赖时间或随机

## 3 · 允许改的路径

- `src/cyrene_mind/application/extraction.py`（新建）
- `tests/test_extraction.py`（新建）
- `docs/deliveries/S3-01-交付说明.md`

## 4 · 禁止改的路径

- `errors.py`、`domain/models.py`、`application/ports.py`、`application/service.py`
- `adapters/**`、`tests/conftest.py`、其他既有测试
- 生产库、运行中的插件目录
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
```

必须覆盖：四类正例各至少两条、四类反例各至少两条、助手消息 0 条、同一输入两次输出一致、
注入 LLM 回调时走回调、不注入时纯规则且不报错。

## 6 · 交付

必须真推：`git push -u origin s3/01-extraction-entry`，附 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交。
最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
