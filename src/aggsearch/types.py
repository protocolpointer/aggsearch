"""统一数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SearchResult:
    """一条搜索结果（归一化后）。"""

    title: str
    url: str
    snippet: str = ""
    source: str = ""
    rank: int = 0
    published: str | None = None
    score: float = 0.0
    sources: list[str] = field(default_factory=list)
    id: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "source": self.source,
            "sources": self.sources or [self.source],
            "rank": self.rank,
            "published": self.published,
            "score": round(self.score, 6),
        }


@dataclass
class SourceError:
    source: str
    error: str

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "error": self.error}


@dataclass
class SearchResponse:
    query: str
    results: list[SearchResult]
    meta: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "results": [r.to_dict() for r in self.results],
            "meta": self.meta,
        }


@dataclass
class Page:
    """read_url 的返回。"""

    url: str
    final_url: str
    title: str
    text: str
    byline: str | None = None
    published: str | None = None
    truncated: bool = False
    from_cache: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "final_url": self.final_url,
            "title": self.title,
            "byline": self.byline,
            "published": self.published,
            "chars": len(self.text),
            "truncated": self.truncated,
            "from_cache": self.from_cache,
            "text": self.text,
        }


class SearchError(Exception):
    """搜索相关错误的基类。"""


class AllSourcesFailedError(SearchError):
    """所有搜索源都失败。"""

    def __init__(self, query: str, errors: list[SourceError]) -> None:
        self.query = query
        self.errors = errors
        detail = "; ".join(f"{e.source}: {e.error}" for e in errors) or "无可用源"
        super().__init__(f"所有搜索源均失败（query={query!r}）：{detail}")


class FetchError(SearchError):
    """网页抓取失败。"""


class ProviderBlocked(SearchError):
    """搜索源返回反爬拦截页（验证码/安全验证）。

    必须显式报错而不是返回空列表，否则会被当成"没有结果"静默吞掉，
    且不会触发熔断。
    """
