# Pilot 策略 wheel 落位与隔离宿主（77165ce）

| 项 | 值 |
| --- | --- |
| 源码提交 | `77165ce4fca16a3642d9c1546e795f96e49bd988`（PR #37） |
| 构件 | `cyrene_mind-0.1.0-py3-none-any.whl`（96,812 B） |
| PR 声明 SHA-256 | `dfbfa0060d33ed7b944845f11aad2a86cf6cf3987822fab1949263c5aeca86c8` |
| 首轮重建 SHA-256 | `b3d2306cb6bc07ea7f07f8379d88d40b2ce0003bb439578731329de18516bacd` |
| 复现重建 SHA-256 | `7c6775b5e80c2dd763498ad3fbccd09536e7cdc5071866e02d1223342f8be704` |
| 内容指纹 | `895805d5b9ece399c054516bbfd18db3b5b6a38d277e1b5ba760baeeee00cefc` |
| 私有落位（宿主） | `/root/astrbot-data/data/wheels/cyrene_mind/0.1.0-77165ce/` |
| 私有落位（仓库内） | `docs/deliveries/S3-37-data/wheels/`（wheel + `SHA256SUMS` + `manifest.json`） |
| 隔离宿主 | `/root/astrbot-data/data/iso-env/0.1.0-77165ce`（AstrBot 4.30.3 + Python 3.12.14） |
| 安装验证 | [install-verification-77165ce.json](install-verification-77165ce.json) |

## SHA 对不上的原因

同一份 `77165ce` 重建两次得到不同 SHA，体积都恰好 96,812 B：wheel 是 zip，内部文件时间戳与顺序参与字节流。改 `SOURCE_DATE_EPOCH` 再建仍是第三个值。

结论：**wheel 的 SHA-256 不能当内容指纹**。本单同时记 `content_fingerprint`——对 wheel 内 34 个条目按「路径:文件 SHA-256」排序后再取 SHA-256，只随内容变化。

PR 里那个 `dfbfa006…86c8` 的构件本机没有原始文件，无法核对；现在落位的是由 `77165ce` 重建的同尺寸构件。

## 私有落位

```
/root/astrbot-data/data/wheels/cyrene_mind/0.1.0-77165ce/
├── cyrene_mind-0.1.0-py3-none-any.whl
├── SHA256SUMS        # 重建件的 SHA-256
└── manifest.json     # 源码提交、PR 声明 SHA、重建 SHA、内容指纹、构建命令
```

目录权限 `a+rX`，AstrBot 与本工作区同机同文件系统，插件侧按绝对路径即可取到，不经过任何 HTTP 服务。

## 隔离宿主

- 建 venv 后**先装 wheel**，再把 AstrBot 的 site-packages 作为 `.pth` 追加——顺序反了会让宿主里旧版 `cyrene_mind` 抢到导入
- 校验：`cyrene_mind` 解析到 venv 的 site-packages；`sys.path` 不含仓库 `src`；`astrbot 4.30.3` 可导入

## 四种结果实测

| 问法 | kind | 引用 | 说明 |
| --- | --- | --- | --- |
| 10月29日班会几点开 | `answer` | t-a | 直接给 16:00 |
| 10月29日班会几点开始、带队老师是谁 | `partial` | t-a | `must_state` = 必须说明缺少人员 |
| 班会几点开（两场） | `clarify` | 空 | ask 带两个候选日期，options 带 evidence_id / event_time / summary |
| 最近一次教研会在几点（未来事件） | `blank` | 空 | `must_state` = 不得推测任何未给出的值 |

`all_four_ok: true`。

## 仓库内固定件与安装验证（2026-12-08）

从 `77165ce` 的干净 worktree（`/tmp/core-77165ce`，无未跟踪改动）重建，构建命令 `uv build --wheel --out-dir /tmp/wheels-77165ce -p /usr/bin/python3.12`，产物 96,812 B。

- 复现重建 SHA-256：`7c6775b5e80c2dd763498ad3fbccd09536e7cdc5071866e02d1223342f8be704`
- 内容指纹：`895805d5b9ece399c054516bbfd18db3b5b6a38d277e1b5ba760baeeee00cefc`，与首轮落位件一致 → 字节时间戳不同，内容相同
- 登记：`wheels/manifest.json`（源码提交、树、PR 声明 SHA、重建 SHA、内容指纹、构建命令、两条私有路径）
- 校验：`wheels/SHA256SUMS`

隔离安装（`/tmp/venv-77165ce`，Python 3.12.3，`--no-deps`）：

- `cyrene_mind.__file__` 落在 venv 的 `site-packages`，`sys.path` 不含仓库 `src`
- `importlib.metadata.version("cyrene-mind")` = `0.1.0`
- `decide_answer()` 四种结果 `answer / partial / clarify / blank` 全通过（`all_four_ok: true`）
- wheel 内 30 个 `.py` 与安装后文件 SHA-256 比对 30/30 一致

插件侧取用：私有仓库内按 `docs/deliveries/S3-37-data/wheels/cyrene_mind-0.1.0-py3-none-any.whl` 取件，先核 `SHA256SUMS`，再 `pip install --no-deps <whl>`；同机部署可直接用宿主绝对路径。两条路径内容相同，以内容指纹为准。

## 未做

未装进运行中的 AstrBot、未改配置、未启用开关；插件 #5 未动。
