"""多源结果融合：URL 去重 + 标题去重 + RRF 排序。"""

from __future__ import annotations

from difflib import SequenceMatcher

from .normalize import canonical_url, host_of, title_key
from .types import SearchResult


def _similar(a: str, b: str, threshold: float = 0.9) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    return SequenceMatcher(None, a, b).ratio() >= threshold


def _merge_into(target: SearchResult, extra: SearchResult) -> None:
    """把 extra 的信息合并进 target（target 保留为主记录）。"""
    for src in extra.sources or [extra.source]:
        if src and src not in target.sources:
            target.sources.append(src)
    if extra.source and extra.source not in target.sources:
        target.sources.append(extra.source)

    # 摘要取更长的（截断前），发布时间补空
    if len(extra.snippet or "") > len(target.snippet or ""):
        target.snippet = extra.snippet
    if not target.published and extra.published:
        target.published = extra.published
    # 保留更靠前的排名
    if extra.rank and (not target.rank or extra.rank < target.rank):
        target.rank = extra.rank
        target.source = extra.source


def _diversify(
    results: list[SearchResult], limit: int, max_per_source: int
) -> list[SearchResult]:
    """限制单一来源占比，避免聚合结果退化成单源。

    超出上限的结果先延后，最后按分数补位，所以只有在来源数量足够时才生效。
    """
    picked: list[SearchResult] = []
    deferred: list[SearchResult] = []
    counts: dict[str, int] = {}

    for r in results:
        if len(picked) >= limit:
            break
        source = r.source or "unknown"
        if counts.get(source, 0) >= max_per_source:
            deferred.append(r)
            continue
        picked.append(r)
        counts[source] = counts.get(source, 0) + 1

    for r in deferred:
        if len(picked) >= limit:
            break
        picked.append(r)

    picked.sort(key=lambda r: -r.score)
    return picked


def fuse(
    results: list[SearchResult],
    weights: dict[str, float] | None = None,
    *,
    k: int = 60,
    max_results: int | None = None,
    max_per_source: int | None = None,
) -> list[SearchResult]:
    """融合多源结果。

    1. 同一 URL（归一化后）合并
    2. 同域名 + 标题高度相似合并
    3. RRF 打分：score = Σ weight(src) / (k + rank_src)
    """
    weights = weights or {}

    # --- 第一轮：按归一化 URL 归并 ---
    by_url: dict[str, dict] = {}
    order: list[str] = []

    for r in results:
        if not r.title or not r.url:
            continue
        key = canonical_url(r.url)
        if not key:
            continue
        bucket = by_url.get(key)
        if bucket is None:
            bucket = by_url[key] = {"rep": r, "ranks": {}, "sources": []}
            order.append(key)
            r.sources = list(r.sources) or ([r.source] if r.source else [])
        else:
            _merge_into(bucket["rep"], r)
            bucket["rep"].sources = bucket["rep"].sources or []

        if r.source:
            bucket["ranks"][r.source] = min(
                bucket["ranks"].get(r.source, 10**6), r.rank or 10**6
            )
        for src in r.sources or ([r.source] if r.source else []):
            if src and src not in bucket["sources"]:
                bucket["sources"].append(src)

    merged: list[SearchResult] = []
    for key in order:
        bucket = by_url[key]
        rep: SearchResult = bucket["rep"]
        # 重新计算代表来源：跨源中排名最好的那个
        best_src, best_rank = None, 10**6
        for src, rank in bucket["ranks"].items():
            if rank < best_rank:
                best_src, best_rank = src, rank
        if best_src:
            rep.source = best_src
            rep.rank = best_rank if best_rank < 10**6 else rep.rank
        rep.sources = bucket["sources"] or ([rep.source] if rep.source else [])
        rep._ranks = dict(bucket["ranks"])  # type: ignore[attr-defined]
        merged.append(rep)

    # --- 第二轮：同域名标题相似 + 跨站转载归并 ---
    final: list[SearchResult] = []
    for cand in merged:
        host = host_of(cand.url)
        tkey = title_key(cand.title)
        hit = None
        for existing in final:
            existing_key = title_key(existing.title)
            same_host = host_of(existing.url) == host
            if same_host and _similar(existing_key, tkey):
                hit = existing
                break
            # 不同域名但标题完全一致且足够长 → 典型的跨站转载
            if not same_host and len(tkey) >= 8 and existing_key == tkey:
                hit = existing
                break
        if hit is None:
            final.append(cand)
            continue

        _merge_into(hit, cand)
        ranks = getattr(hit, "_ranks", {})
        for src, rank in getattr(cand, "_ranks", {}).items():
            ranks[src] = min(ranks.get(src, 10**6), rank)
        hit._ranks = ranks  # type: ignore[attr-defined]

    # --- RRF 打分 ---
    for r in final:
        ranks = getattr(r, "_ranks", {}) or {r.source: r.rank or 1}
        score = 0.0
        for src, rank in ranks.items():
            if not rank or rank >= 10**6:
                continue
            score += weights.get(src, 1.0) / (k + rank)
        r.score = score
        if hasattr(r, "_ranks"):
            delattr(r, "_ranks")

    final.sort(key=lambda r: (-r.score, r.rank or 10**6, len(r.url)))

    if max_results is not None:
        if max_per_source is not None and 0 < max_per_source < max_results:
            final = _diversify(final, max_results, max_per_source)
        else:
            final = final[:max_results]

    for i, r in enumerate(final, 1):
        r.id = i
    return final
