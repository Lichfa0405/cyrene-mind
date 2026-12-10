# Stage 3 单账号旁路：真机首次跑通记录（2026-12-06）

## 结果

21:58:52 一次真实私聊召回，影子完整跑通，真机首次产出 `shadow_diff`。

```text
21:58:52.291 core_shadow:164  Core 影子清理旧模块缓存 20 个后重试
21:58:52.319 core_shadow:150  Core 影子就绪 limit=10
21:58:52.330 adapters.astrbot_shadow:290
 {"common_count": 1, "legacy_count": 8, "shadow_count": 10,
  "only_legacy_count": 7, "only_shadow_count": 9, "order_equal": false,
  "query_chars": 21, "event_ref": "sha256:a26aafed319a193b",
  "subject_ref": "sha256:5f5998cc88a4c238"}
```

零写入：副本与正式库均 `memories 268 / events 4929 / source_refs 268`，WAL 0 字节。

## 三个真机根因（全部由日志定位）

1. **命名空间键错** — 真实事件 `platform_meta.id` = `webchat`（网页端入口，再路由到 NapCat 的 QQ 私聊），不是 `093`。`093` 只是 `unified_msg_origin` 前缀。修复：映射改为 `{"webchat": {...}, "093": {...}}`。
2. **整数 actor** — AstrBot 4.30.3 `get_sender_id()` 在 `user_id` 非 str 时返回空串；改为回读 `message_obj.sender.user_id` 并统一规范化（`7de24c5`）。
3. **`sys.modules` 残留旧版 `cyrene_mind`** — 宿主进程运行两天余，早期插件插过工作区 `src`，缓存里那份适配器无 `subject_map`，构造时报 `TypeError`。修复：捕获 `TypeError` 后清 `cyrene_mind*` 缓存重试一次，`RLock` 防自锁（`a0320e0`）。

## 本轮观测性改动（插件 `s3/obs-skip-log`）

| 提交 | 内容 |
| --- | --- |
| `7d82b32` | 门禁跳过打 INFO（`reason` + `count`）；`_shadow_compare` 入口一次性探针（`has_event` / `query` 布尔） |
| `b061cee` | 跳过日志补 `ns_len` / `actor_len` / `map_ns` / `map_actors` |
| `08ea846` | 跳过日志补 `ns`（连接实例 id，非会员账号） |
| `a0320e0` | `TypeError` 时清旧模块缓存并重试一次 |

验收脚本每轮复跑 **39/39**；另造「旧版缓存」现场验证重试路径成功。

远端：Gitee `lcf-ego/cyrene_memory` 与本机 Gitea 均已推 `s3/obs-skip-log` = `a0320e0`；GitHub 当时被网络阻断，待补推。

## 收尾状态

- `core_shadow_enable = false`，插件目录 `7dcfa39`，22:01:54 已重载回旧插件
- 映射（`webchat` + `093`）与副本 `core_trial_copy.db` 保留
- 设计待办：事件命名空间来自宿主实例（`webchat`），不等于投递通道（`aiocqhttp`/`093`）。多入口同账号时需把「宿主实例」与「投递通道」分开建模，单账号首版无影响。
