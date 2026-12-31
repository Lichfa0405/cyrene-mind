"""EXP-12 · 服务健康与故障监测（离线实验，只读合成数据）。"""

from .health import build_report, percentile
from .records import HealthConfig, read_samples

__all__ = ["HealthConfig", "build_report", "percentile", "read_samples"]
