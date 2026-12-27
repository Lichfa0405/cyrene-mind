"""EXP-02 用量与费用核算原型（离线合成，仅标准库与 Decimal）。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

SCHEMA_VERSION = "exp02.usage_ledger.v1"
TOTAL_INPUT_SEMANTICS = (
    "cache_inclusive: total_input_tokens = cache_hit_input_tokens + cache_miss_input_tokens"
)
MILLION = Decimal(1_000_000)
MAX_TOKENS = 2**60
MAX_RATE = Decimal("1000000000")
MAX_BUDGET = Decimal("1000000000000000")
ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
PRICE_RE = re.compile(r"^[0-9]+(?:\.[0-9]{1,6})?$")
DATE_ONLY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
USAGE_FIELDS = (
    "cache_hit_input_tokens",
    "cache_miss_input_tokens",
    "output_tokens",
)
RATE_REQUIRED_FIELDS = (
    "model",
    "currency",
    "effective_from",
    "cache_hit_input_per_million",
    "cache_miss_input_per_million",
    "output_per_million",
)


class ValidationError(ValueError):
    """输入、费率表或预算配置非法；显式失败，不静默修正。"""


def _require_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValidationError(f"{field} 必须匹配 [A-Za-z0-9._:-]{{1,128}}")
    return value


def parse_timestamp(value: Any, *, allow_date_only: bool = False) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("时间戳必须是非空字符串")
    text = value.strip()
    if allow_date_only and DATE_ONLY_RE.fullmatch(text):
        try:
            return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise ValidationError("时间戳日期非法") from exc
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError("时间戳不是合法 ISO 8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValidationError("时间戳必须携带时区偏移")
    return parsed.astimezone(timezone.utc)


def _parse_decimal(value: Any, field: str, *, max_value: Decimal) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValidationError(f"{field} 必须是十进制字符串或整数，拒绝浮点数")
    text = value if isinstance(value, str) else str(value)
    if not PRICE_RE.fullmatch(text):
        raise ValidationError(f"{field} 必须是非负数且最多 6 位小数")
    number = Decimal(text)
    if not number.is_finite() or number < 0 or number > max_value:
        raise ValidationError(f"{field} 超出允许范围")
    return number


def parse_tokens(value: Any, field: str) -> int:
    if type(value) is not int or not 0 <= value < MAX_TOKENS:
        raise ValidationError(f"{field} 必须是非负整数（拒绝布尔/浮点/字符串）")
    return value


def decimal_str(value: Decimal) -> str:
    """输出精确十进制字符串，不使用科学计数法，零统一为 "0"。"""
    if value == 0:
        return "0"
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


@dataclass(frozen=True)
class RateWindow:
    model: str
    currency: str
    effective_from: datetime
    effective_to: Optional[datetime]
    cache_hit_input_per_million: Decimal
    cache_miss_input_per_million: Decimal
    output_per_million: Decimal

    def covers(self, at: datetime) -> bool:
        if at < self.effective_from:
            return False
        return self.effective_to is None or at < self.effective_to


class RateTable:
    """带生效时间窗的费率表；同一模型的生效窗口不允许重叠。"""

    def __init__(self, windows: Iterable[RateWindow]) -> None:
        by_model: dict[str, list[RateWindow]] = {}
        for window in windows:
            by_model.setdefault(window.model, []).append(window)
        for model, items in by_model.items():
            ordered = sorted(items, key=lambda item: item.effective_from)
            for previous, current in zip(ordered, ordered[1:]):
                if previous.effective_to is None or current.effective_from < previous.effective_to:
                    raise ValidationError(f"模型 {model} 的费率生效窗口重叠")
            by_model[model] = ordered
        self._by_model = by_model

    @classmethod
    def from_document(cls, document: Any) -> RateTable:
        if not isinstance(document, dict) or not isinstance(document.get("rates"), list):
            raise ValidationError("费率表根对象必须包含 rates 数组")
        allowed = set(RATE_REQUIRED_FIELDS) | {"effective_to"}
        windows: list[RateWindow] = []
        for index, item in enumerate(document["rates"]):
            label = f"rates[{index}]"
            if not isinstance(item, dict):
                raise ValidationError(f"{label} 必须是对象")
            unknown = set(item) - allowed
            if unknown:
                raise ValidationError(f"{label} 含未知字段: {', '.join(sorted(unknown))}")
            missing = set(RATE_REQUIRED_FIELDS) - set(item)
            if missing:
                raise ValidationError(f"{label} 缺少字段: {', '.join(sorted(missing))}")
            model = _require_id(item["model"], f"{label}.model")
            currency = item["currency"]
            if not isinstance(currency, str) or not CURRENCY_RE.fullmatch(currency):
                raise ValidationError(f"{label}.currency 必须是 3 位大写字母")
            effective_from = parse_timestamp(item["effective_from"], allow_date_only=True)
            effective_to: Optional[datetime] = None
            if item.get("effective_to") is not None:
                effective_to = parse_timestamp(item["effective_to"], allow_date_only=True)
                if effective_to <= effective_from:
                    raise ValidationError(f"{label}.effective_to 必须晚于 effective_from")
            windows.append(
                RateWindow(
                    model=model,
                    currency=currency,
                    effective_from=effective_from,
                    effective_to=effective_to,
                    cache_hit_input_per_million=_parse_decimal(
                        item["cache_hit_input_per_million"],
                        f"{label}.cache_hit_input_per_million",
                        max_value=MAX_RATE,
                    ),
                    cache_miss_input_per_million=_parse_decimal(
                        item["cache_miss_input_per_million"],
                        f"{label}.cache_miss_input_per_million",
                        max_value=MAX_RATE,
                    ),
                    output_per_million=_parse_decimal(
                        item["output_per_million"],
                        f"{label}.output_per_million",
                        max_value=MAX_RATE,
                    ),
                )
            )
        return cls(windows)

    @classmethod
    def load(cls, path: str | Path) -> RateTable:
        try:
            raw = Path(path).read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise ValidationError(f"无法读取费率表: {exc}") from exc
        try:
            document = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"费率表不是合法 JSON: {exc.msg}") from exc
        return cls.from_document(document)

    def lookup(self, model: str, at: datetime) -> Optional[RateWindow]:
        for window in self._by_model.get(model, []):
            if window.covers(at):
                return window
        return None


@dataclass(frozen=True)
class Receipt:
    call_id: str
    task_id: str
    model: str
    timestamp: datetime
    status: str
    usage_present: bool
    cache_hit_input_tokens: Optional[int]
    cache_miss_input_tokens: Optional[int]
    output_tokens: Optional[int]

    @property
    def date(self) -> str:
        return self.timestamp.date().isoformat()


@dataclass(frozen=True)
class Budget:
    task_id: str
    currency: str
    limit: Decimal


def parse_receipt(document: Any) -> Receipt:
    """按白名单提取回执字段；未知字段（例如提示词/原始响应）直接忽略且不落账。"""
    if not isinstance(document, dict):
        raise ValidationError("回执必须是 JSON 对象")
    for field in ("call_id", "task_id", "model", "timestamp", "status"):
        if field not in document:
            raise ValidationError(f"缺少字段 {field}")
    call_id = _require_id(document["call_id"], "call_id")
    task_id = _require_id(document["task_id"], "task_id")
    model = _require_id(document["model"], "model")
    timestamp = parse_timestamp(document["timestamp"])
    status = document["status"]
    if status not in ("success", "failed"):
        raise ValidationError("status 必须是 success 或 failed")

    raw_usage = document.get("usage")
    if raw_usage is None:
        usage_present = False
        raw_usage = {}
    elif isinstance(raw_usage, dict):
        usage_present = bool(raw_usage)
    else:
        raise ValidationError("usage 必须是对象或 null")

    values: dict[str, Optional[int]] = {name: None for name in USAGE_FIELDS}
    for name in USAGE_FIELDS:
        if name in raw_usage:
            values[name] = parse_tokens(raw_usage[name], f"usage.{name}")
    if "input_tokens" in raw_usage:
        input_total = parse_tokens(raw_usage["input_tokens"], "usage.input_tokens")
        hit = values["cache_hit_input_tokens"]
        miss = values["cache_miss_input_tokens"]
        if hit is not None and miss is not None and values["output_tokens"] is not None:
            if input_total != hit + miss:
                raise ValidationError("usage.input_tokens 与 cache_hit + cache_miss 不一致")
    return Receipt(
        call_id=call_id,
        task_id=task_id,
        model=model,
        timestamp=timestamp,
        status=status,
        usage_present=usage_present,
        cache_hit_input_tokens=values["cache_hit_input_tokens"],
        cache_miss_input_tokens=values["cache_miss_input_tokens"],
        output_tokens=values["output_tokens"],
    )


def load_budgets_from_document(document: Any) -> list[Budget]:
    if not isinstance(document, dict) or not isinstance(document.get("budgets"), list):
        raise ValidationError("预算表根对象必须包含 budgets 数组")
    allowed = {"task_id", "currency", "limit"}
    budgets: list[Budget] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(document["budgets"]):
        label = f"budgets[{index}]"
        if not isinstance(item, dict):
            raise ValidationError(f"{label} 必须是对象")
        unknown = set(item) - allowed
        if unknown:
            raise ValidationError(f"{label} 含未知字段: {', '.join(sorted(unknown))}")
        missing = allowed - set(item)
        if missing:
            raise ValidationError(f"{label} 缺少字段: {', '.join(sorted(missing))}")
        task_id = _require_id(item["task_id"], f"{label}.task_id")
        currency = item["currency"]
        if not isinstance(currency, str) or not CURRENCY_RE.fullmatch(currency):
            raise ValidationError(f"{label}.currency 必须是 3 位大写字母")
        limit = _parse_decimal(item["limit"], f"{label}.limit", max_value=MAX_BUDGET)
        key = (task_id, currency)
        if key in seen:
            raise ValidationError(f"重复的预算项: {task_id}/{currency}")
        seen.add(key)
        budgets.append(Budget(task_id=task_id, currency=currency, limit=limit))
    return budgets


def load_budgets(path: str | Path) -> list[Budget]:
    try:
        raw = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValidationError(f"无法读取预算表: {exc}") from exc
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"预算表不是合法 JSON: {exc.msg}") from exc
    return load_budgets_from_document(document)


class _BucketAccumulator:
    def __init__(self) -> None:
        self.calls_total = 0
        self.known_cost_calls = 0
        self.unknown_cost_calls = 0
        self.failed_no_usage_calls = 0
        self.usage_calls = 0
        self.duplicate_replays = 0
        self.cache_hit = 0
        self.cache_miss = 0
        self.output = 0
        self.known_cost: dict[str, Decimal] = {}
        self.unknown_reasons: dict[str, int] = {}


def _conflict_fields(first: Receipt, others: Sequence[Receipt]) -> list[str]:
    fields: list[str] = []
    for name in ("task_id", "model", "status"):
        if any(getattr(other, name) != getattr(first, name) for other in others):
            fields.append(name)
    if any(other.timestamp != first.timestamp for other in others):
        fields.append("timestamp")
    if any(other.usage_present != first.usage_present for other in others):
        fields.append("usage")
    for name in USAGE_FIELDS:
        if any(getattr(other, name) != getattr(first, name) for other in others):
            fields.append(f"usage.{name}")
    return fields


def _record_unknown(
    bucket: _BucketAccumulator,
    issue_sink: list[dict[str, Any]],
    *,
    reason: str,
    call_id: str,
    date: Optional[str] = None,
    task_id: Optional[str] = None,
    model: Optional[str] = None,
) -> None:
    bucket.unknown_cost_calls += 1
    bucket.unknown_reasons[reason] = bucket.unknown_reasons.get(reason, 0) + 1
    issue: dict[str, Any] = {"kind": "unknown_cost", "call_id": call_id, "reason": reason}
    if date is not None:
        issue["date"] = date
    if task_id is not None:
        issue["task_id"] = task_id
    if model is not None:
        issue["model"] = model
    issue_sink.append(issue)


def _account_receipt(
    bucket: _BucketAccumulator,
    receipt: Receipt,
    rates: RateTable,
    issues: list[dict[str, Any]],
) -> None:
    bucket.calls_total += 1
    if receipt.status == "failed" and not receipt.usage_present:
        bucket.failed_no_usage_calls += 1
        return
    if not receipt.usage_present:
        _record_unknown(
            bucket,
            issues,
            reason="usage_missing",
            call_id=receipt.call_id,
            date=receipt.date,
            task_id=receipt.task_id,
            model=receipt.model,
        )
        return
    hit = receipt.cache_hit_input_tokens
    miss = receipt.cache_miss_input_tokens
    output = receipt.output_tokens
    if hit is None or miss is None:
        _record_unknown(
            bucket,
            issues,
            reason="cache_fields_missing",
            call_id=receipt.call_id,
            date=receipt.date,
            task_id=receipt.task_id,
            model=receipt.model,
        )
        return
    if output is None:
        _record_unknown(
            bucket,
            issues,
            reason="output_missing",
            call_id=receipt.call_id,
            date=receipt.date,
            task_id=receipt.task_id,
            model=receipt.model,
        )
        return

    bucket.usage_calls += 1
    bucket.cache_hit += hit
    bucket.cache_miss += miss
    bucket.output += output

    rate = rates.lookup(receipt.model, receipt.timestamp)
    if rate is None:
        _record_unknown(
            bucket,
            issues,
            reason="rate_missing",
            call_id=receipt.call_id,
            date=receipt.date,
            task_id=receipt.task_id,
            model=receipt.model,
        )
        return
    amount = (
        Decimal(hit) * rate.cache_hit_input_per_million
        + Decimal(miss) * rate.cache_miss_input_per_million
        + Decimal(output) * rate.output_per_million
    ) / MILLION
    bucket.known_cost_calls += 1
    bucket.known_cost[rate.currency] = bucket.known_cost.get(rate.currency, Decimal(0)) + amount


def _build_budget_alerts(
    budgets: Sequence[Budget],
    accumulators: Mapping[tuple[str, str, str], _BucketAccumulator],
) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    for budget in sorted(budgets, key=lambda item: (item.task_id, item.currency)):
        known = Decimal(0)
        unknown_calls = 0
        for (_date, task_id, _model), bucket in accumulators.items():
            if task_id != budget.task_id:
                continue
            known += bucket.known_cost.get(budget.currency, Decimal(0))
            unknown_calls += bucket.unknown_cost_calls
        alerts.append(
            {
                "task_id": budget.task_id,
                "currency": budget.currency,
                "limit": decimal_str(budget.limit),
                "known_cost": decimal_str(known),
                "unknown_cost_calls": unknown_calls,
                "status": "exceeded" if known > budget.limit else "ok",
                "advisory_only": True,
                "service_stopped": False,
            }
        )
    return alerts


def build_ledger(
    lines: Iterable[str],
    rates: RateTable,
    budgets: Sequence[Budget] = (),
) -> dict[str, Any]:
    """两遍处理：先解析并按 call_id 归类，再聚合并输出账单。"""
    issues: list[dict[str, Any]] = []
    occurrences: dict[str, list[tuple[int, Receipt]]] = {}
    for line_number, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            document = json.loads(stripped)
        except json.JSONDecodeError as exc:
            issues.append(
                {
                    "kind": "invalid_receipt",
                    "line": line_number,
                    "reason": f"invalid_json: {exc.msg}",
                }
            )
            continue
        try:
            receipt = parse_receipt(document)
        except ValidationError as exc:
            issues.append(
                {"kind": "invalid_receipt", "line": line_number, "reason": str(exc)}
            )
            continue
        occurrences.setdefault(receipt.call_id, []).append((line_number, receipt))

    accumulators: dict[tuple[str, str, str], _BucketAccumulator] = {}
    for call_id, seen in occurrences.items():
        first_line, first = seen[0]
        key = (first.date, first.task_id, first.model)
        bucket = accumulators.setdefault(key, _BucketAccumulator())
        others = [receipt for _, receipt in seen[1:]]
        if others and any(receipt != first for receipt in others):
            bucket.calls_total += 1
            bucket.unknown_cost_calls += 1
            bucket.unknown_reasons["conflicting_replay"] = (
                bucket.unknown_reasons.get("conflicting_replay", 0) + 1
            )
            issues.append(
                {
                    "kind": "conflict",
                    "call_id": call_id,
                    "lines": [line for line, _ in seen],
                    "fields": _conflict_fields(first, others),
                    "date": first.date,
                    "task_id": first.task_id,
                    "model": first.model,
                }
            )
            continue
        if others:
            bucket.duplicate_replays += len(others)
        _account_receipt(bucket, first, rates, issues)

    buckets_out: list[dict[str, Any]] = []
    total_calls = 0
    total_known_calls = 0
    total_unknown_calls = 0
    total_failed_no_usage = 0
    total_usage_calls = 0
    total_replays = 0
    total_hit = 0
    total_miss = 0
    total_output = 0
    total_known_cost: dict[str, Decimal] = {}
    total_unknown_reasons: dict[str, int] = {}

    for key in sorted(accumulators):
        date, task_id, model = key
        bucket = accumulators[key]
        total_input = bucket.cache_hit + bucket.cache_miss
        buckets_out.append(
            {
                "date": date,
                "task_id": task_id,
                "model": model,
                "calls_total": bucket.calls_total,
                "known_cost_calls": bucket.known_cost_calls,
                "unknown_cost_calls": bucket.unknown_cost_calls,
                "failed_no_usage_calls": bucket.failed_no_usage_calls,
                "usage_calls": bucket.usage_calls,
                "duplicate_replays": bucket.duplicate_replays,
                "usage": {
                    "cache_hit_input_tokens": bucket.cache_hit,
                    "cache_miss_input_tokens": bucket.cache_miss,
                    "output_tokens": bucket.output,
                    "total_input_tokens": total_input,
                },
                "known_cost": {
                    currency: decimal_str(bucket.known_cost[currency])
                    for currency in sorted(bucket.known_cost)
                },
                "unknown_reasons": {
                    reason: bucket.unknown_reasons[reason]
                    for reason in sorted(bucket.unknown_reasons)
                },
            }
        )
        total_calls += bucket.calls_total
        total_known_calls += bucket.known_cost_calls
        total_unknown_calls += bucket.unknown_cost_calls
        total_failed_no_usage += bucket.failed_no_usage_calls
        total_usage_calls += bucket.usage_calls
        total_replays += bucket.duplicate_replays
        total_hit += bucket.cache_hit
        total_miss += bucket.cache_miss
        total_output += bucket.output
        for currency, amount in bucket.known_cost.items():
            total_known_cost[currency] = total_known_cost.get(currency, Decimal(0)) + amount
        for reason, count in bucket.unknown_reasons.items():
            total_unknown_reasons[reason] = total_unknown_reasons.get(reason, 0) + count

    invalid_lines = sum(1 for issue in issues if issue["kind"] == "invalid_receipt")
    totals = {
        "calls_total": total_calls,
        "known_cost_calls": total_known_calls,
        "unknown_cost_calls": total_unknown_calls,
        "failed_no_usage_calls": total_failed_no_usage,
        "usage_calls": total_usage_calls,
        "duplicate_replays": total_replays,
        "invalid_lines": invalid_lines,
        "usage": {
            "cache_hit_input_tokens": total_hit,
            "cache_miss_input_tokens": total_miss,
            "output_tokens": total_output,
            "total_input_tokens": total_hit + total_miss,
        },
        "known_cost": {
            currency: decimal_str(total_known_cost[currency])
            for currency in sorted(total_known_cost)
        },
        "unknown_reasons": {
            reason: total_unknown_reasons[reason] for reason in sorted(total_unknown_reasons)
        },
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "total_input_semantics": TOTAL_INPUT_SEMANTICS,
        "buckets": buckets_out,
        "totals": totals,
        "budget_alerts": _build_budget_alerts(budgets, accumulators),
        "issues": issues,
    }


def build_ledger_from_paths(
    receipts_path: str | Path,
    rates_path: str | Path,
    budgets_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    rates = RateTable.load(rates_path)
    budgets = load_budgets(budgets_path) if budgets_path is not None else []
    try:
        text = Path(receipts_path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValidationError(f"无法读取回执文件: {exc}") from exc
    return build_ledger(text.splitlines(), rates, budgets)


def render_text(report: Mapping[str, Any]) -> str:
    """人类可读账单（仅展示，不含停服务动作）。"""
    lines: list[str] = []
    lines.append("EXP-02 usage ledger (offline synthetic prototype)")
    lines.append(f"schema: {report['schema_version']}")
    lines.append(f"total_input: {report['total_input_semantics']}")
    lines.append("")
    lines.append("BUCKETS (date | task | model)")
    for bucket in report["buckets"]:
        usage = bucket["usage"]
        known = " ".join(
            f"{currency}={amount}" for currency, amount in bucket["known_cost"].items()
        ) or "none"
        unknown_reasons = " ".join(
            f"{reason}={count}" for reason, count in bucket["unknown_reasons"].items()
        ) or "none"
        lines.append(f"[{bucket['date']}] {bucket['task_id']} / {bucket['model']}")
        lines.append(
            "  calls={calls_total} known={known_cost_calls} unknown={unknown_cost_calls} "
            "failed_no_usage={failed_no_usage_calls} usage_calls={usage_calls} "
            "replays={duplicate_replays}".format(**bucket)
        )
        lines.append(
            f"  usage cache_hit={usage['cache_hit_input_tokens']} "
            f"cache_miss={usage['cache_miss_input_tokens']} "
            f"total_input={usage['total_input_tokens']} output={usage['output_tokens']}"
        )
        lines.append(f"  known_cost {known}")
        lines.append(f"  unknown_reasons {unknown_reasons}")
    totals = report["totals"]
    totals_usage = totals["usage"]
    total_known = " ".join(
        f"{currency}={amount}" for currency, amount in totals["known_cost"].items()
    ) or "none"
    total_reasons = " ".join(
        f"{reason}={count}" for reason, count in totals["unknown_reasons"].items()
    ) or "none"
    lines.append("")
    lines.append(
        "TOTALS calls={calls_total} known={known_cost_calls} unknown={unknown_cost_calls} "
        "failed_no_usage={failed_no_usage_calls} usage_calls={usage_calls} "
        "replays={duplicate_replays} invalid_lines={invalid_lines}".format(**totals)
    )
    lines.append(
        f"  usage cache_hit={totals_usage['cache_hit_input_tokens']} "
        f"cache_miss={totals_usage['cache_miss_input_tokens']} "
        f"total_input={totals_usage['total_input_tokens']} "
        f"output={totals_usage['output_tokens']}"
    )
    lines.append(f"  known_cost {total_known}")
    lines.append(f"  unknown_reasons {total_reasons}")
    lines.append("")
    lines.append("BUDGET ALERTS (display only; service is never stopped)")
    if not report["budget_alerts"]:
        lines.append("  none")
    for alert in report["budget_alerts"]:
        lines.append(
            f"  {alert['task_id']} {alert['currency']}: known={alert['known_cost']} "
            f"limit={alert['limit']} status={alert['status']} "
            f"unknown_calls={alert['unknown_cost_calls']} "
            f"advisory_only={str(alert['advisory_only']).lower()} "
            f"service_stopped={str(alert['service_stopped']).lower()}"
        )
    lines.append("")
    lines.append(f"ISSUES {len(report['issues'])}")
    for issue in report["issues"]:
        kind = issue["kind"]
        if kind == "invalid_receipt":
            lines.append(f"  invalid_receipt line={issue['line']} reason={issue['reason']}")
        elif kind == "conflict":
            lines.append(
                f"  conflict call_id={issue['call_id']} lines={issue['lines']} "
                f"fields={issue['fields']}"
            )
        else:
            lines.append(
                f"  unknown_cost call_id={issue['call_id']} reason={issue['reason']} "
                f"bucket={issue.get('date')}/{issue.get('task_id')}/{issue.get('model')}"
            )
    return "\n".join(lines) + "\n"
