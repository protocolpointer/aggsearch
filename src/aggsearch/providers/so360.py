"""360 搜索（www.so.com）搜索源。"""

from __future__ import annotations

import re

from ..http import fetch
from ..types import SearchResult
from .base import Provider, ensure_not_blocked, first, parse_html, register, text_of

ENDPOINT = "https://www.so.com/s"
MAX_SNIPPET = 260

# 摘要尾部常见的站点名与互动按钮文字
_SITE_TAIL = re.compile(r"\s*[A-Za-z0-9.\-]+\.(?:com|cn|net|org|io|co|edu)\s*$")
_BUTTON_TAIL = re.compile(r"(反馈|举报|查看详情|阅读全文|展开全文|更多)$")


def _clean_snippet(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    text = _SITE_TAIL.sub("", text)
    text = _BUTTON_TAIL.sub("", text).strip()
    return text


@register
class So360Provider(Provider):
    name = "so360"
    weight = 0.9

    def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: str = "any",
        lang: str = "zh-CN",
        timeout: float = 6.0,
    ) -> list[SearchResult]:
        params = {"q": query, "src": "srp"}
        # 360 的时效参数未验证，按 any 处理（见 PRD 8.3）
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
        for li in doc.cssselect("li.res-list"):
            anchor = first(li, "h3.res-title a")
            if anchor is None:
                anchor = first(li, "h3 a")
            if anchor is None:
                continue

            # 360 的真实地址在 data-mdurl 上，href 是自家跳转
            url = (anchor.get("data-mdurl") or anchor.get("href") or "").strip()
            if not url.startswith("http"):
                continue

            title = text_of(anchor) or text_of(first(li, "h3"))
            if not title:
                continue

            snippet = (
                text_of(first(li, ".res-desc"))
                or text_of(first(li, ".res-comm-con"))
                or _fallback_snippet(li, title)
            )
            snippet = _clean_snippet(snippet)

            out.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    source="so360",
                    rank=len(out) + 1,
                    published=None,
                    sources=["so360"],
                )
            )
            if len(out) >= max_results:
                break

        return out


def _fallback_snippet(li, title: str) -> str:
    """没有 .res-desc 时，用整块文本减去标题后的内容兜底。"""
    raw = text_of(li)
    if title and title in raw:
        raw = raw.replace(title, " ", 1)
    if len(raw) > MAX_SNIPPET:
        raw = raw[:MAX_SNIPPET].rstrip() + "…"
    return raw
