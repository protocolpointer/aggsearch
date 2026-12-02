"""Bing（cn.bing.com）搜索源。"""

from __future__ import annotations

from ..http import fetch
from ..types import SearchResult
from .base import Provider, ensure_not_blocked, first, parse_html, register, text_of

ENDPOINT = "https://cn.bing.com/search"

# Bing 的时效过滤单位是分钟
RECENCY_MINUTES = {
    "day": "1440",
    "week": "10080",
    "month": "43200",
    "year": "525600",
}


@register
class BingProvider(Provider):
    name = "bing"
    weight = 1.0

    def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: str = "any",
        lang: str = "zh-CN",
        timeout: float = 6.0,
    ) -> list[SearchResult]:
        params = {
            "q": query,
            "count": str(max(10, min(max_results, 50))),
            "setlang": "zh-CN" if lang.lower().startswith("zh") else "en",
        }
        if recency in RECENCY_MINUTES:
            params["qft"] = f"+filterui:age-lt{RECENCY_MINUTES[recency]}"

        res = fetch(ENDPOINT, params=params, timeout=timeout)
        if res.status != 200:
            raise RuntimeError(f"HTTP {res.status}")
        ensure_not_blocked(res.text, self.name)
        return self.parse(res.text, max_results=max_results)

    @staticmethod
    def parse(html: str, max_results: int = 10) -> list[SearchResult]:
        doc = parse_html(html)
        if doc is None:
            return []

        out: list[SearchResult] = []
        for li in doc.cssselect("li.b_algo"):
            anchor = first(li, "h2 a")
            if anchor is None:
                anchor = first(li, "a.tilk")
            if anchor is None:
                continue

            url = (anchor.get("href") or "").strip()
            # 跳过 Bing 自家的中转链接（/ck/a 形式解包成本高，且多为广告位）
            if not url.startswith("http") or "bing.com/ck/" in url:
                continue

            title = text_of(first(li, "h2")) or text_of(anchor)
            if not title:
                continue

            snippet = text_of(first(li, ".b_caption p")) or text_of(first(li, "p"))
            published = text_of(first(li, ".news_dt")) or text_of(
                first(li, "span.news_dt")
            )

            out.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    source="bing",
                    rank=len(out) + 1,
                    published=published or None,
                    sources=["bing"],
                )
            )
            if len(out) >= max_results:
                break

        return out
