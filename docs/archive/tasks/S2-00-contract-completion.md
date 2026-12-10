# S2-00 · 契约补齐：错误模型 + 契约测试

状态：ready
基准 Commit：`720fbcb`

## 目标
把契约 v1 里已经写明、但代码里还不存在的东西落地：统一错误模型、DTO 边界校验测试、Ports 签名核验。这是 Stage 2 唯一的公共接口入口，后续所有任务都以它为基准。

## 非目标
不改 DTO 字段名与语义；不新增 Ports 方法（除确有缺口且经用户批准）；不实现业务用例。

## 前置依赖
契约 v1（`docs/decisions/17_Core契约冻结_v1_20261203.md`）已采纳。

## 输入资料
· `docs/decisions/17_Core契约冻结_v1_20261203.md` 第四节（六类错误）
· `src/cyrene_mind/domain/models.py`
· `src/cyrene_mind/application/ports.py`
· `tests/test_domain_models.py`

## allowed_paths（只可改这些）
· `src/cyrene_mind/errors.py`（新建）
· `src/cyrene_mind/domain/models.py`（只改校验异常的**类型**：`ValueError` → `ValidationError`；字段名、顺序、语义、不变量一律不动）
· `tests/test_contracts.py`（新建）
· `tests/test_domain_models.py`（既有断言随异常类型同步）
· `docs/` 下与本任务相关的说明

## protected_paths（禁止修改）
· `src/cyrene_mind/application/ports.py`（改动须先提案）
· `src/cyrene_mind/application/service.py`（属 S2-03）
· 运行中的插件目录

## 实现要求
1 新建 `errors.py`：`CyreneError(code, message, *, retryable=False, partial=None)` 基类 + 六类子类 `ValidationError` / `NotFound` / `Conflict` / `ProviderUnavailable` / `PolicyDenied` / `StorageError`；每个子类固定 `code` 字符串常量。
   其中 `partial` 是「部分完成」的兼容性扩展：形如 `{"completed": ["event"], "pending": ["memory"], "idempotency_key": "..."}`，默认 `None`。它只描述进度，不携带业务数据；由本任务一次性定死，后续 Agent 不得自行改结构。
2 契约测试：八条数据不变量每条至少一个反例；六类错误各自的 code 与 retryable 正确；`StorageError(partial=...)` 能正确构造与被断言。
3 DTO 异常统一（已定方案 A）：`models.py` 里所有校验失败改抛 `ValidationError`，全文件不再出现 `ValueError`；只改异常类型，不动字段与不变量。
   `get_profile()` 在 Port 上返回 `ProfileSnapshot | None`，服务层负责把 `None` 转成 `NotFound`——这条边界写进 `docs/`。
4 Ports 核验：确认五个 Protocol 的写入方法都带 `idempotency_key`，缺则记入问题清单提交给用户，不擅自改。

## 验收标准
· `pytest -q tests/test_contracts.py tests/test_domain_models.py` 全绿
· 第 1–6 条不变量各有 ≥1 个 `pytest.raises(ValidationError)` 用例
· 第 7 条（召回带 `source_refs`）与第 8 条（同 key 幂等）**不得伪造 ValidationError**：写成边界声明测试并注明承接任务（S2-04 / S2-02+S2-03），口径见 `docs/decisions/ADR-0002-contract-gaps.md`
· `grep -c "ValueError" src/cyrene_mind/domain/models.py` 结果为 0
· 提交信息列出「新增/未改动」的公共成员清单

## 交付格式
提交哈希、变更文件清单、pytest 输出、公共接口增量清单（供后续任务引用）。

## 风险与回滚
若发现契约本身有矛盾：不改代码，先在提交信息与回复里指出，由用户裁决。
