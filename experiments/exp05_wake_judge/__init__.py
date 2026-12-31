"""EXP-05 · 轻量唤醒判断器评测（合成数据、离线、仅建议，不执行任何唤醒）。

本包只做一件事：读取合成会话特征，输出四类建议之一与理由。
它不导入任何宿主、模型、数据库或网络代码，也不存在任何副作用路径。
"""

from .models import (
    ACTION_LABELS,
    ACTIONS,
    SCHEMA_VERSION,
    ConversationFeatures,
    FeatureError,
    Judgement,
    KeywordHit,
    parse_case,
)
from .rules import (
    Classifier,
    ClassifierUnavailable,
    RuleBaselineClassifier,
    available_classifiers,
    get_classifier,
)

__all__ = [
    "ACTIONS",
    "ACTION_LABELS",
    "SCHEMA_VERSION",
    "Classifier",
    "ClassifierUnavailable",
    "ConversationFeatures",
    "FeatureError",
    "Judgement",
    "KeywordHit",
    "RuleBaselineClassifier",
    "available_classifiers",
    "get_classifier",
    "parse_case",
]
