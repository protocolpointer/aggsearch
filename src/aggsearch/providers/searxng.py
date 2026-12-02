"""SearXNG 搜索源（面向服务器部署：本地/容器里跑一个 SearXNG 后启用）。

本地没有 Docker 时默认不可用；设置 AGGSEARCH_SEARXNG_URL 即自动启用。
"""

from __future__ import annotations

import json
import os

from ..http import fetch
from ..types import SearchResult
from .base import Provider, register


@register
class SearxngProvider(Provider):
    name = "searxng"
    weight = 1.0

    def __init__(self) -> None:
        self._base: str | None = None

    def configure(self, config) -> None:  # noqa: ANN001 - 由 engine 传入 Config
        self._base = getattr(config, "searxng_url", None)

    def _base_url(self) -> str:
        return (self._base or os.environ.get("AGGSEARCH_SEARXNG_URL") or "").rstrip("/")

    def available(self) -> bool:
        return bool(self._base_url())

    def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: str = "any",
        lang: str = "zh-CN",
        timeout: float = 6.0,
    ) -> list[SearchResult]:
        base = self._base_url()
        if not base:
            raise RuntimeError("未配置 SearXNG 地址（AGGSEARCH_SEARXNG_URL）")

        params = {"q": query, "format": "json", "safesearch": "1"}
        if recency in ("day", "week", "month", "year"):
            params["time_range"] = recency

        res = fetch(f"{base}/search", params=params, timeout=timeout, rate_limit=False)
        if res.status != 200:
            raise RuntimeError(f"HTTP {res.status}")

        try:
            data = json.loads(res.text)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "SearXNG 未返回 JSON（检查 settings.yml 中的 search.formats 是否包含 json）"
            ) from exc

        out: list[SearchResult] = []
        for i, item in enumerate(data.get("results", []), 1):
            url = (item.get("url") or "").strip()
            title = (item.get("title") or "").strip()
            if not url or not title:
                continue
            engines = item.get("engines")
            if not engines and item.get("engine"):
                engines = [item["engine"]]
            engines = engines or []
            out.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=(item.get("content") or "").strip(),
                    source="searxng",
                    rank=i,
                    published=item.get("publishedDate"),
                    sources=["searxng"] + [f"searx:{e}" for e in engines][:3],
                )
            )
            if len(out) >= max_results:
                break
        return out
