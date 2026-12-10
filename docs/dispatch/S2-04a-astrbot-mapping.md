# 派发单 · S2-04a AstrBot 消息映射层

> 自包含派发单：拿到就能开工，不需要问背景。
> 仓库：Cyrene-Mind（私有）　基准 Commit：`bb36e32`
> 你的分支：`s2/04a-astrbot-mapping`　你的 worktree：`../wt-s2-04a`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s2-04a -b s2/04a-astrbot-mapping bb36e32
cd ../wt-s2-04a
```

`<GITEE_TOKEN>` 由派单人单独提供，不要写进提交、日志或任何文件。
环境：Python 3.12；包本体零运行时依赖，开发工具走 `pip install -e ".[dev]"`。

## 1 · 并行约定（重要）

现在同时开工的有三份，文件归属是切开的。你**只碰自己那几行路径**，别人的文件只读。
你不需要等别人，也不需要替别人做决定；发现别人的接口不够用，写进交付说明，不自己改。
## 2 · 你要做什么

只做"消息 → Core DTO"的纯映射，不接宿主、不做召回、不落库。

1 `src/cyrene_mind/adapters/astrbot_mapping.py`（新建）
　把一条 AstrBot 消息（dict：session_id、sender_id、sender_name、content、timestamp、message_type）转成 `EventEnvelope`。
　字段映射写清并做成常量表，便于复核：session → subject/session_id、sender → actor、role、UTC 时间戳。
　纯函数，不 import astrbot 任何模块，输入是 dict。
2 `MemoryRecord` 只留一个「候选 → 记录」的签名与空实现，**不接真实候选来源**。
　严禁把每条聊天消息直接当一条记忆（见 STAGE2_PLAN 第 4.5 节写入边界）。
3 `docs/adapters_astrbot.md`：字段映射表 + 一段"为什么普通消息只转 EventEnvelope"。

## 3 · 允许改的路径

- `src/cyrene_mind/adapters/astrbot_mapping.py`（新建）
- `tests/test_astrbot_mapping.py`（新建）
- `docs/adapters_astrbot.md`（新建）

## 4 · 禁止改的路径

- `adapters/fakes.py`、`tests/conftest.py`、`tests/test_fakes.py`（S2-02 在做）
- `application/service.py`、`tests/test_service.py`（S2-03 待做）
- `errors.py`、`domain/models.py`、`application/ports.py`
- 运行中的插件目录 —— 全程只读
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q tests/test_astrbot_mapping.py
ruff check .
mypy src
```

必须覆盖：时间戳统一成 UTC、缺字段时的行为（抛 ValidationError 而不是 KeyError）、群聊与私聊的消息类型都能映射、
中文内容与特殊字符不被破坏。

## 6 · 交付

> 交付说明必须写成文件：`docs/deliveries/<任务号>-交付说明.md`，随分支提交，不要只在会话里口述。
> 文件里写六节：提交哈希与分支、变更文件清单、验收命令与输出、未解决问题、回滚说明、与派发单的差异。


提交到 `s2/04a-astrbot-mapping`，不合并、不推 main。交回来：提交哈希、文件清单、命令输出、未解决问题与回滚说明。
提交信息格式：`feat(adapters): AstrBot 消息映射层`。
