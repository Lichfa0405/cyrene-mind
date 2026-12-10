# 最终 wheel（main f364705）

合并链：#40 → #39 → #37，main 头 `f364705`。

| 项 | 值 |
|---|---|
| 源码 | `f364705`（合并后 main） |
| wheel | `cyrene_mind-0.1.0-py3-none-any.whl`（97,464 B） |
| SHA-256 | `29076c0a635aac0d158bfa48ec147fc666cfc1cd02dc9135c1fad3e19dd38253` |
| 内容指纹 | `5179676ae5eda3da08d2a750ba25df0388b9101a5bf52fef78383ff8349244b3` |
| 构建 | `uv build --wheel --out-dir dist` |

## 归档位置

· 仓库内：`docs/deliveries/S3-37-data/wheels/final-f364705/`
· 本机私有：`/root/astrbot-data/data/wheels/cyrene_mind/final-f364705/`

旧的双向验收入口 `docs/deliveries/S3-37-data/wheels/cyrene_mind-0.1.0-py3-none-any.whl`（`7c6775b5…`）保持原样不动：`tests/test_policy_independence_check.py` 用它守住基线字节。

## 说明

wheel 字节级不可复现（zip 时间戳），同一源码不同次构建 SHA 不同。校验请用「源码提交 + 内容指纹」，不要把 wheel 字节 SHA 当指纹跨环境 pin，否则各方构建必然互相打架。

全仓 pytest 通过。
