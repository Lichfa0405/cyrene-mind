# astrbot_plugin_token_observer · Token 观测

只统计、不存正文的 Token 观测插件，为后续上下文优化做数据准备。

## 数据来源

· token 真值：AstrBot 自带 `provider_stats` 表（逐轮记账，含工具循环每一步）
· 上下文构成：`on_llm_request` 采样（每轮首次请求）——system prompt 字数、prompt 总字数、记忆注入字数、历史条数/字数、工具调用
· 拿不到的一律写空并在 usage_state 标 `unavailable`，不做估算

## 命令

· `/tok` 或 `/tok 今日` — 近 24 小时
· `/tok 昨日` — 近 48 小时
· `/tok 7d` — 近 N 天
· `/tok 状态` — 采样条数、队列、异常计数、保留策略
· `/tok 导出` — 两份 CSV（上下文构成 + token 真值）

## 配置

`enabled`、`keep_days`（0 = 永久保留）、`flush_interval`、`export_dir`、`umo_tags`（JSON，umo 原文或其 12 位哈希 → 标签名）

## 边界

· 不修改记忆插件与核心代码，只读钩子与只读数据库
· 不保存任何消息正文；umo 只存 sha1 前 12 位；prompt 只存长度与前缀指纹
· 所有钩子异常吞掉并计数，写盘异步批量，不影响主对话
