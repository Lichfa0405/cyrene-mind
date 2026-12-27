"""Load synthetic catalog and request scenarios from samples/*.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .model_router import ModelEntry, Provider, RouteRequest, ValidationError

__all__ = ["SAMPLES_DIR", "build_request", "load_catalog", "load_scenarios"]

SAMPLES_DIR = Path(__file__).resolve().parent / "samples"


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValidationError(f"无法读取样例文件 {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValidationError(f"样例文件 {path} 不是合法 JSON: {exc}") from exc


def load_catalog(path: str | Path | None = None) -> tuple[list[Provider], list[ModelEntry]]:
    file_path = Path(path) if path is not None else SAMPLES_DIR / "catalog.json"
    data = _read_json(file_path)
    if not isinstance(data, Mapping):
        raise ValidationError("catalog.json 顶层必须是对象")
    raw_providers = data.get("providers")
    raw_models = data.get("models")
    if not isinstance(raw_providers, list) or not isinstance(raw_models, list):
        raise ValidationError("catalog.json 需要 providers 与 models 数组")
    providers = [
        Provider(provider_id=item["provider_id"], tier=item["tier"])
        for item in raw_providers
    ]
    models = [
        ModelEntry(
            alias=item["alias"],
            provider_id=item["provider_id"],
            capabilities=frozenset(item.get("capabilities", ())),
            max_data_level=item["max_data_level"],
            quality=float(item["quality"]),
            cost_per_1k=float(item.get("cost_per_1k", 0.0)),
            enabled=bool(item.get("enabled", True)),
        )
        for item in raw_models
    ]
    return providers, models


def load_scenarios(path: str | Path | None = None) -> list[dict[str, Any]]:
    file_path = Path(path) if path is not None else SAMPLES_DIR / "requests.json"
    data = _read_json(file_path)
    if not isinstance(data, list):
        raise ValidationError("requests.json 顶层必须是数组")
    for index, item in enumerate(data):
        if not isinstance(item, Mapping) or not isinstance(item.get("request"), Mapping):
            raise ValidationError(f"requests.json 第 {index} 项缺少 request 对象")
    return [dict(item) for item in data]


def build_request(scenario: Mapping[str, Any]) -> RouteRequest:
    raw = scenario["request"] if "request" in scenario else scenario
    if not isinstance(raw, Mapping):
        raise ValidationError("request 必须是对象")
    return RouteRequest(
        request_id=raw["request_id"],
        required_capabilities=tuple(raw.get("required_capabilities", ())),
        data_level=raw["data_level"],
        allowed_providers=raw.get("allowed_providers"),
        budget_ms=raw["budget_ms"],
        sensitive_egress_grants=tuple(raw.get("sensitive_egress_grants", ())),
        attempt_timeout_ms=raw.get("attempt_timeout_ms"),
    )
