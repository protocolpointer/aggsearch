"""结果过滤：剔除搜索引擎自家聚合页、视频页与明显无效的条目。"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from .types import SearchResult

# 这些域名下的 /s、/search 页是聚合页而非内容页
_AGGREGATOR_HOSTS = (
    "360kan.com",
    "so.com",
    "sogou.com",
    "bing.com",
    "baidu.com",
    "google.com",
)

_CSS_HINTS = re.compile(
    r"\{[^{}]*:[^{}]*\}|!important|display\s*:|margin\s*:|padding\s*:|font-size\s*:",
    re.I,
)
_MIN_TITLE_LEN = 4
_MIN_SNIPPET_LEN = 8


def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _is_aggregator_page(result: SearchResult) -> bool:
    host = _host(result.url)
    if not host:
        return True
    for domain in _AGGREGATOR_HOSTS:
        if host == domain or host.endswith("." + domain):
            return True
    return False


def _snippet_is_markup(snippet: str) -> bool:
    if not snippet:
        return False
    css = len(_CSS_HINTS.findall(snippet))
    braces = snippet.count("{") + snippet.count("}")
    if css >= 1 or braces >= 4:
        return True
    # 符号占比过高的摘要多半是样式/脚本残片
    symbols = sum(1 for ch in snippet if ch in "{};#@!<>\\/*")
    return len(snippet) > 20 and symbols / len(snippet) > 0.12


def clean_result(result: SearchResult) -> SearchResult | None:
    """返回清洗后的结果；无法使用时返回 None。"""
    title = (result.title or "").strip()
    snippet = (result.snippet or "").strip()

    if len(title) < _MIN_TITLE_LEN:
        return None
    if not result.url or not result.url.startswith("http"):
        return None
    if _is_aggregator_page(result):
        return None

    if snippet and _snippet_is_markup(snippet):
        snippet = ""
    if 0 < len(snippet) < _MIN_SNIPPET_LEN:
        snippet = ""

    result.title = title
    result.snippet = snippet
    return result


def clean_results(results: list[SearchResult]) -> list[SearchResult]:
    out: list[SearchResult] = []
    for result in results:
        cleaned = clean_result(result)
        if cleaned is not None:
            out.append(cleaned)
    return out
