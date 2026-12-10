"""组合根：把 Core 的应用层接到真实存储上。

在这之前，仓库里有两种「能跑」的形态：

* 迁移脚本直接 ``store.append_event`` / ``store.save_many``——数据进去了，但绕过了 Service；
* 评测与管线测试接 ``adapters.fakes``——逻辑对，但碰不到真实库。

于是出现了那种尴尬状态：水管两头都装好了，中间那截是空的。本模块就是中间那截。

设计约束（来自 ``17_Core契约冻结_v1``）
---------------------------------------
* 组合根只做**装配**，不含业务判断：开关从 :class:`PipelineConfig` 读，默认全关，
  调用方要什么自己显式打开；
* Core 不出现宿主名。这里只有 SQLite，没有任何 ``astrbot`` / ``dsh`` 字样，
  宿主适配是别的包的事；
* 生命周期显式。:class:`Runtime` 是上下文管理器，退出即关库，不留悬挂连接。

为什么迁移走的不是 ``record()``
-------------------------------
``record()`` 是**实时写入**：事件是真相源，从事件里抽候选。历史迁移是**还原**：
两边都已知，键也已在库里存在过。混用会让重跑产生重复，所以还原走
``import_events`` / ``import_memories``，键原样透传。两条路的存在本身就是文档。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService


class FixedClock:
    """A clock pinned to one instant — for tests and for reproducible replays."""

    def __init__(self, now: datetime | None = None) -> None:
        self._now = now if now is not None else datetime.now(UTC)

    def now_utc(self) -> datetime:
        return self._now


def full_pipeline() -> PipelineConfig:
    """Every switch on. What "接线完成" means when someone asks."""
    return PipelineConfig(
        enable_extraction=True,
        enable_dedup=True,
        enable_ranking=True,
        enable_gate=True,
        enable_budget=True,
    )


def legacy_pipeline() -> PipelineConfig:
    """Every switch off — reproduces the pre-S3-20 behaviour exactly."""
    return PipelineConfig()


@dataclass(slots=True)
class Runtime:
    """A wired Core: one SQLite store plus the service that owns it."""

    store: SQLiteStore
    service: MemoryApplicationService
    config: PipelineConfig

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> Runtime:
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()


def build_runtime(
    db_path: str | Path,
    config: PipelineConfig | None = None,
    *,
    extractor: Any = None,
    clock: Any = None,
) -> Runtime:
    """Wire a :class:`Runtime` around ``db_path``.

    ``config`` defaults to :func:`legacy_pipeline` on purpose: silently turning
    the new pipeline on for an existing database would change behaviour without
    anyone asking. Callers opt in with :func:`full_pipeline`.
    """
    resolved = config if config is not None else legacy_pipeline()
    store = SQLiteStore(db_path)
    try:
        service = MemoryApplicationService(
            memories=store,
            events=store,
            config=resolved,
            extractor=extractor,
            clock=clock,
        )
    except Exception:
        store.close()
        raise
    return Runtime(store=store, service=service, config=resolved)
