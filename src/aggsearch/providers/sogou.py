"""搜狗（www.sogou.com）搜索源。"""

from __future__ import annotations

from ..http import fetch
from ..types import SearchResult
from .base import Provider, absolutize, ensure_not_blocked, first, parse_html, register, text_of

ENDPOINT = "https://www.sogou.com/web"
BASE = "https://www.sogou.com"

# 搜狗 tsn：1 一天 / 2 一周 / 3 一月 / 4 一年
RECENCY_TSN = {"day": "1", "week": "2", "month": "3", "year": "4"}


@register
class SogouProvider(Provider):
    name = "sogou"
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
        params = {"query": query, "ie": "utf8", "num": str(max(10, min(max_results, 50)))}
        if recency in RECENCY_TSN:
            params["tsn"] = RECENCY_TSN[recency]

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
        for h3 in doc.cssselect("h3.vr-title"):
            anchor = first(h3, "a[href]")
            if anchor is None:
                continue

            url = absolutize(BASE, anchor.get("href") or "")
            if not url.startswith("http"):
                continue

            title = text_of(anchor) or text_of(h3)
            if not title:
                continue

            snippet = _find_snippet(h3)
            published = _find_published(h3)

            out.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    source="sogou",
                    rank=len(out) + 1,
                    published=published,
                    sources=["sogou"],
                )
            )
            if len(out) >= max_results:
                break

        return out


def _class_of(el) -> str:
    return (el.get("class") or "") if el is not None else ""


def _find_snippet(h3) -> str:
    """摘要通常紧跟在标题后的 div 里，class 含 summary / base-ellipsis。"""
    # 1) 紧邻兄弟节点
    node = h3.getnext()
    hops = 0
    while node is not None and hops < 4:
        cls = _class_of(node)
        if "summary" in cls or "base-ellipsis" in cls or "str-text-info" in cls:
            text = text_of(node)
            if text:
                return text
        if node.tag == "h3":
            break
        node = node.getnext()
        hops += 1

    # 2) 父容器内查找
    parent = h3.getparent()
    if parent is not None:
        for div in parent.iter("div"):
            cls = _class_of(div)
            if "summary" in cls or "base-ellipsis" in cls:
                text = text_of(div)
                if text:
                    return text
    return ""


def _find_published(h3) -> str | None:
    parent = h3.getparent()
    if parent is None:
        return None
    for node in parent.iter():
        cls = _class_of(node)
        if "date" in cls or "time" in cls:
            text = text_of(node)
            if text and len(text) <= 32:
                return text
    return None
