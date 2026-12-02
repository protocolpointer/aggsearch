"""aggsearch：零成本多源聚合网络搜索。"""

from __future__ import annotations

from .engine import search, sources_health
from .extract import read_url
from .render import format_for_llm
from .types import (
    AllSourcesFailedError,
    FetchError,
    Page,
    SearchError,
    SearchResponse,
    SearchResult,
    SourceError,
)

__version__ = "0.1.0"

__all__ = [
    "search",
    "read_url",
    "format_for_llm",
    "sources_health",
    "SearchResult",
    "SearchResponse",
    "SearchError",
    "AllSourcesFailedError",
    "FetchError",
    "Page",
    "SourceError",
    "__version__",
]
