"""搜索源包：导入即注册。"""

from __future__ import annotations

from .base import (  # noqa: F401
    REGISTRY,
    Provider,
    available_names,
    export_state,
    health,
    import_state,
    is_open,
    make,
    negative_clear,
    negative_record,
    negative_skip,
    record_failure,
    record_success,
    register,
    reset_health,
)

# 导入具体实现以触发注册
from . import bing, searxng, so360, sogou  # noqa: E402,F401

__all__ = [
    "REGISTRY",
    "Provider",
    "available_names",
    "export_state",
    "health",
    "import_state",
    "is_open",
    "make",
    "negative_clear",
    "negative_record",
    "negative_skip",
    "record_failure",
    "record_success",
    "register",
    "reset_health",
]
