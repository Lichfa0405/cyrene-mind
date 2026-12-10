# 派发单 · S3-10 真实库只读盘点

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`0e5836c`
> 你的分支：`s3/10-readonly-inventory`　worktree：`../wt-s3-10`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-10 -b s3/10-readonly-inventory 0e5836c
cd ../wt-s3-10
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志、文件。

## 1 · 这一步只读，不能写

盘点两个真实库，产出报告。**全程只读**，且必须先复制到临时目录再查——

```
cp <源库> /tmp/inv_cyrene_memory.db
```

直接连线上库做任何写操作（含建表、VACUUM、ANALYZE、事务提交）一律禁止。
如果复制后发现文件在变，记下来并停手报告。

## 2 · 要知道的两个库

· `/root/astrbot-data/data/plugin_data/astrbot_plugin_cyrene_memory/cyrene_memory.db`（新插件）
· livingmemory 的库（路径自行确认，不要猜；找不到就报告）

## 3 · 产出四份文档到 `docs/migration/`

1 `01_cyrene_memory_schema.md`：表结构、行数、字段含义、索引、疑似冗余列
2 `02_livingmemory_schema.md`：同上，另记两库同名字段的口径差异
3 `03_两库映射与冲突清单.md`：能对上的字段/条目、对不上的原因、疑似重复、疑似孤儿
4 `04_质量报告.md`：去重率、来源可追溯率（有 source_refs 的比例）、空内容/超长内容/时间异常计数

每条结论都要带**可复现的查询语句与结果行数**，不要只写结论。

## 4 · 允许改的路径

- `docs/migration/**`（新建）
- `docs/deliveries/S3-10-交付说明.md`
- `tools/inventory_*.py`（可选，只读脚本）

## 5 · 禁止

- 不改任何库文件；不在源库上执行任何写语句
- 不改 `src/`、`tests/`、`pyproject.toml`
- 不把真实内容（聊天原文、个人信息）抄进报告，只写统计与结构；需要举例时脱敏
- 不推 `main`

## 6 · 验收

· 四份文档齐全，每条结论带查询与行数
· 报告里**不含**真实聊天原文、手机号、住址等个人信息
· 说明复制到临时目录这一步的实际命令与源库大小

## 7 · 交付

必须真推：`git push -u origin s3/10-readonly-inventory`，并贴 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交。
最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
