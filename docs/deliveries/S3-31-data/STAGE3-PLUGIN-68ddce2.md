# 插件 Stage 3 首版隔离宿主验收（68ddce2 + wheel 2375b6c1）

| 项 | 值 |
| --- | --- |
| 插件提交 | `68ddce205cf0435f1306bfb11254ff7663d77a28`（`s3/shadow-private-pilot`） |
| Core 构件 | `cyrene_mind-0.1.0-py3-none-any.whl` |
| wheel SHA-256 | `853110496258a4955f6e71b274da26bcf53777c42471089f74f61a83d3d42959` |
| 宿主版本 | AstrBot **4.30.3**（与现网同一份 site-packages） |
| Python | 3.12.14（与现网一致） |
| 夹具命令 | `python3 tests/acceptance/stage3_acceptance.py --wheel <whl> --json …/stage3_plugin_68ddce2_acceptance.json` |
| 夹具结果 | `all_checks_passed: true`、`result: pass`、**29/29** 检查项通过 |

## 夹具覆盖（脚本自建临时 venv，只装 wheel `--no-deps`）

- `core_imported_from_installed_site_packages`：导入路径为临时 venv 的 `site-packages`，非仓库 `src`
- `wheel_sha256_matches_build_record`
- 门禁前移：`gate_group_*`、`gate_unknown_actor_*`、`gate_missing_map_*`、`gate_missing_namespace_*` 均 **`build_runtime_calls = 0`**；`gate_valid_private_first_trigger_builds_runtime` = 1
- `plugin_call_site_forwards_trusted_fields`、`plugin_call_site_uses_platform_id_not_platform_name`
- `plugin_does_not_mutate_legacy_candidates`（旧回包不变）
- `plugin_shadow_logs_have_no_body_or_identifier`、`init_failure_log_has_no_db_path`
- `missing_core_package_skips_shadow`、`missing_core_db_skips_shadow`
- `runtime_shutdown_closes_connection`、`no_shadow_means_no_interference`

## 真实宿主补测（真实 astrbot 4.30.3 + wheel + 生产库一致性副本）

环境：`/tmp/iso-env`（venv 内装 wheel，`astrbot` 4.30.3 来自与现网相同的 site-packages）；库：`/tmp/iso_core.db` 由 `sqlite3.backup` 从生产库一致性复制（12 709 888 B）。只读副本，生产库全程未写。

- 插件包按包名导入成功：`astrbot_plugin_cyrene_memory.main`；`sys.path.insert` = False、`core_shadow_src` = False、`get_platform_id` 使用 = True
- 真实 `AstrMessageEvent` 具备 `get_platform_id` / `get_message_type`
- 授权私聊首次触发（namespace `093` → actor `100000000`）：`legacy_count 2`、`shadow_count 10`，runtime 正常构建
- 群聊 / 未授权 actor / 未知命名空间：均在门禁处直接跳过，`build_runtime` 未再调用
- 写入计数 `memories 268 / events 4929 / source_refs 268` 三次采样完全一致 → **零写入**
- 日志字段仅 `event`、`event_ref: sha256:…`、`subject_ref: sha256:…`、计数与 `query_chars`；不含昵称、正文、原始 ID
- 生产库同期计数 `memories 268 / events 4929 / source_refs 268` 未变

## 备注

- 版本号仍为 `0.1.0`，构件以源码 SHA + wheel SHA-256 识别。
- 未安装进运行中的 AstrBot、未改配置、未重载、未启用；运行中插件仍为 `7dcfa39`，`core_shadow_enable = false`。
