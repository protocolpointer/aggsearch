"""检索编排：并发多源、缓存、熔断、融合。"""

from __future__ import annotations

import hashlib
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .cache import Cache
from .config import Config, load_config
from .filters import clean_results
from .fusion import fuse
from .providers import available_names, is_open, make, record_failure, record_success
from .resolve import resolve_many
from .types import (
    AllSourcesFailedError,
    SearchError,
    SearchResponse,
    SearchResult,
    SourceError,
)

MAX_WORKERS = 6


def _result_from_dict(d: dict) -> SearchResult:
    return SearchResult(
        title=d.get("title", ""),
        url=d.get("url", ""),
        snippet=d.get("snippet", ""),
        source=d.get("source", ""),
        rank=int(d.get("rank") or 0),
        published=d.get("published"),
        score=float(d.get("score") or 0.0),
        sources=list(d.get("sources") or []),
    )


def _query_key(query: str, source: str, n: int, recency: str, lang: str) -> str:
    raw = f"{query}|{source}|{n}|{recency}|{lang}"
    return "search:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _resolve(names: list[str], cfg: Config) -> tuple[list, list[SourceError]]:
    providers = []
    skipped: list[SourceError] = []
    for name in names:
        provider = make(name)
        configure = getattr(provider, "configure", None)
        if callable(configure):
            configure(cfg)
        if not provider.available():
            skipped.append(SourceError(name, "不可用（未配置）"))
            continue
        if is_open(name):
            skipped.append(SourceError(name, "熔断中，稍后重试"))
            continue
        providers.append(provider)
    return providers, skipped


def search(
    query: str,
    *,
    max_results: int | None = None,
    sources: list[str] | None = None,
    recency: str = "any",
    lang: str = "zh-CN",
    no_cache: bool = False,
    config: Config | None = None,
) -> SearchResponse:
    """多源聚合搜索。

    :raises AllSourcesFailedError: 所有源都失败
    :raises SearchError: 参数或配置问题
    """
    query = (query or "").strip()
    if not query:
        raise SearchError("query 不能为空")

    cfg = config or load_config()
    n = max_results if max_results is not None else cfg.max_results
    n = max(1, min(int(n), 50))

    requested = list(sources) if sources else list(cfg.sources)
    order: list[str] = []
    for name in requested:
        if name not in order:
            order.append(name)

    providers, skipped = _resolve(order, cfg)

    t0 = time.monotonic()
    cache = Cache(
        cfg.cache_path,
        query_ttl=cfg.query_ttl,
        page_ttl=cfg.page_ttl,
        enabled=cfg.cache_enabled and not no_cache,
    )

    raw_results: list[SearchResult] = []
    errors: list[SourceError] = list(skipped)
    used: list[str] = []
    empty: list[str] = []
    cache_hits = 0
    debug_info: dict[str, dict] = {}

    def run(provider) -> tuple[str, list[SearchResult] | None, str | None, bool]:
        name = provider.name
        key = _query_key(query, name, n, recency, lang)
        cached = cache.get_json(key)
        if cached is not None:
            return name, [_result_from_dict(d) for d in cached], None, True
        try:
            got = provider.search(
                query,
                max_results=n,
                recency=recency,
                lang=lang,
                timeout=cfg.timeout,
            )
            cache.set_json(key, [r.to_dict() for r in got], cfg.query_ttl)
            return name, got, None, False
        except Exception as exc:  # noqa: BLE001 - 单源异常不中断整体
            return name, None, f"{type(exc).__name__}: {exc}", False

    if providers:
        submitted: dict[str, float] = {}
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(providers))) as pool:
            futures: dict = {}
            for provider in providers:
                submitted[provider.name] = time.monotonic()
                futures[pool.submit(run, provider)] = provider.name

            for future in as_completed(futures):
                name = futures[future]
                try:
                    src, results, error, hit = future.result()
                except Exception as exc:  # noqa: BLE001
                    src, results, error, hit = name, None, f"{type(exc).__name__}: {exc}", False

                elapsed = round((time.monotonic() - submitted.get(src, time.monotonic())) * 1000)
                if error is not None:
                    record_failure(src)
                    errors.append(SourceError(src, error))
                    debug_info[src] = {"ok": False, "error": error, "ms": elapsed}
                    continue

                record_success(src)
                used.append(src)
                cache_hits += 1 if hit else 0
                got = results or []
                raw_results.extend(got)
                if not got:
                    # 源返回 200 但解析不到结果，多半是被限流或改版，需要暴露出来而不是静默
                    empty.append(src)
                debug_info[src] = {
                    "ok": True,
                    "count": len(got),
                    "empty": not got,
                    "cached": hit,
                    "ms": elapsed,
                }

    cache.close()

    # 解包中转链接，再做杂质过滤（顺序不能反：解包后才能判断真实域名）
    if raw_results:
        mapping = resolve_many([r.url for r in raw_results], max_workers=4, timeout=3.0)
        for result in raw_results:
            real = mapping.get(result.url)
            if real and real != result.url:
                result.url = real
                if result.source not in result.sources:
                    result.sources.append(result.source)
        raw_results = clean_results(raw_results)

    succeeded = [s for s in used]
    if not raw_results and not succeeded:
        raise AllSourcesFailedError(query, errors or [SourceError("all", "无可用搜索源")])

    # 多源可用时限制单源占比，避免聚合退化成单源
    max_per_source = None
    ratio = cfg.max_per_source_ratio
    if len(succeeded) > 1 and 0 < ratio < 1:
        max_per_source = max(1, math.ceil(n * ratio))

    fused = fuse(
        raw_results,
        cfg.weights,
        k=cfg.rrf_k,
        max_results=n,
        max_per_source=max_per_source,
    )

    elapsed_ms = round((time.monotonic() - t0) * 1000)
    meta = {
        "query": query,
        "results_count": len(fused),
        "raw_count": len(raw_results),
        "sources_used": used,
        "sources_failed": [e.to_dict() for e in errors],
        "empty_sources": empty,
        "cache_hits": cache_hits,
        "cached": bool(providers) and cache_hits == len(providers),
        "elapsed_ms": elapsed_ms,
        "recency": recency,
        "debug": debug_info,
    }
    return SearchResponse(query=query, results=fused, meta=meta)


def sources_health() -> list[dict]:
    from .providers import health

    states = health()
    out = []
    for name in sorted(__import__("aggsearch.providers", fromlist=["REGISTRY"]).REGISTRY):
        state = states.get(name, {})
        out.append(
            {
                "name": name,
                "available": name in available_names(),
                "open": state.get("open", False),
                "retry_in": state.get("retry_in", 0.0),
            }
        )
    return out
