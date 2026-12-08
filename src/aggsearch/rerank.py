"""轻量重排：用查询词在标题/摘要中的覆盖率修正 RRF 分数。

不需要向量模型和额外依赖，代价很低；默认关闭，因为它会覆盖纯名次融合的结果，
是否更好取决于查询类型，应该用评测集验证后再默认开启。
"""

from __future__ import annotations

import re

from .types import SearchResult

_SPLIT = re.compile(r"[\s,，、;；/]+")
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _terms(query: str) -> list[str]:
    query = (query or "").strip().lower()
    if not query:
        return []
    # 中文没有空格，按 2-gram 切分，避免整串匹配不上
    if _CJK.search(query) and " " not in query:
        grams = [query[i : i + 2] for i in range(len(query) - 1)]
        return [gram for gram in grams if gram.strip()]
    return [term for term in _SPLIT.split(query) if len(term) >= 2]


def coverage(query: str, text: str) -> float:
    """查询词在文本中的覆盖率，0~1。"""
    terms = _terms(query)
    if not terms:
        return 0.0
    haystack = (text or "").lower()
    hits = sum(1 for term in terms if term in haystack)
    return hits / len(terms)


def rerank(
    results: list[SearchResult],
    query: str,
    *,
    weight: float = 0.5,
) -> list[SearchResult]:
    """按 RRF 分数 × 覆盖率加权后重新排序（就地修改 score）。"""
    if not results:
        return results

    for result in results:
        cov = coverage(query, f"{result.title} {result.snippet}")
        result.score = result.score * (1.0 - weight + weight * cov)

    results.sort(key=lambda item: -item.score)
    for index, result in enumerate(results, 1):
        result.id = index
    return results
