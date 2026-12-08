"""检索编排：并发多源、缓存、熔断、融合。"""

from __future__ import annotations

import hashlib
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .breaker import BreakerStore
from .cache import Cache
from .config import Config, load_config
from .filters import clean_results
from .fusion import fuse
from .providers import (
    REGISTRY,
    available_names,
    export_state,
    health,
    import_state,
    is_open,
    make,
    negative_clear,
    negative_record,
    negative_skip,
    record_failure,
    record_success,
)
from .rerank import rerank as rerank_results
from .resolve import resolve_many
from .rewriters import keyword_variants
from .types import (
    AllSourcesFailedError,
    SearchError,
    SearchResponse,
    SearchResult,
    SourceError,
)

MAX_WORKERS = 6
MAX_TASKS = 12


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
        try:
            provider = make(name)
        except KeyError as exc:
            # 未知源名是调用方参数错误，转成 SearchError 让 CLI/页面给出友好提示
            raise SearchError(str(exc)) from exc

        configure = getattr(provider, "configure", None)
        if callable(configure):
            configure(cfg)
        if not provider.available():
            skipped.append(SourceError(name, "不可用（未配置）"))
            continue
        if is_open(name):
            skipped.append(SourceError(name, "熔断中，稍后重试"))
            continue
        recent = negative_skip(name, cfg.negative_ttl)
        if recent:
            skipped.append(SourceError(name, f"{cfg.negative_ttl}s 内跳过（上次失败：{recent}）"))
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
    expand: bool = False,
    rerank: bool | None = None,
    config: Config | None = None,
) -> SearchResponse:
    """多源聚合搜索。

    :param expand: 是否用 keyword_variants 派生额外查询（多 query 并行检索）
    :param rerank: 是否用查询词覆盖率二次排序；None 表示用配置里的默认值
    :raises AllSourcesFailedError: 所有源都失败
    :raises SearchError: 参数或配置问题（含未知源名）
    """
    query = (query or "").strip()
    if not query:
        raise SearchError("query 不能为空")

    cfg = config or load_config()
    n = max_results if max_results is not None else cfg.max_results
    n = max(1, min(int(n), 50))
    use_rerank = cfg.rerank_default if rerank is None else rerank

    requested = list(sources) if sources else list(cfg.sources)
    order = list(dict.fromkeys(requested))

    queries = [query]
    if expand:
        queries.extend(keyword_variants(query))

    # 熔断状态跨进程持久化：CLI 每次都是新进程，只在内存里等于没有熔断
    breaker = BreakerStore(cfg.cache_path if cfg.cache_enabled else None)
    try:
        import_state(breaker.load())
        return _run_search(
            query,
            cfg=cfg,
            n=n,
            order=order,
            queries=queries,
            recency=recency,
            lang=lang,
            no_cache=no_cache,
            use_rerank=use_rerank,
        )
    finally:
        breaker.save(export_state())
        breaker.close()


def _run_search(
    query: str,
    *,
    cfg: Config,
    n: int,
    order: list[str],
    queries: list[str],
    recency: str,
    lang: str,
    no_cache: bool,
    use_rerank: bool,
) -> SearchResponse:
    providers, skipped = _resolve(order, cfg)

    # 候选池比最终结果大一倍：RRF 只在名次上做融合，池子太小会把好结果截掉
    candidate_n = max(n, min(50, n * 2))

    t0 = time.monotonic()
    cache = Cache(
        cfg.cache_path,
        query_ttl=cfg.query_ttl,
        page_ttl=cfg.page_ttl,
        enabled=cfg.cache_enabled and not no_cache,
    )

    raw_results: list[SearchResult] = []
    errors: list[SourceError] = list(skipped)
    cache_hits = 0

    # 每个源聚合多个查询任务的执行结果
    outcomes: dict[str, dict] = {}

    def run(provider, query_text: str) -> tuple[str, list[SearchResult] | None, str | None, bool]:
        name = provider.name
        key = _query_key(query_text, name, candidate_n, recency, lang)
        cached = cache.get_json(key)
        if cached is not None:
            return name, [_result_from_dict(d) for d in cached], None, True
        try:
            got = provider.search(
                query_text,
                max_results=candidate_n,
                recency=recency,
                lang=lang,
                timeout=cfg.timeout,
            )
            cache.set_json(key, [r.to_dict() for r in got], cfg.query_ttl)
            return name, got, None, False
        except Exception as exc:  # noqa: BLE001 - 单源异常不中断整体
            return name, None, f"{type(exc).__name__}: {exc}", False

    tasks = [(provider, text) for text in queries for provider in providers][:MAX_TASKS]

    def _record(src: str, results, error, hit, elapsed_ms: int) -> None:
        info = outcomes.setdefault(
            src, {"ok": False, "error": None, "count": 0, "cached": False, "ms": 0}
        )
        info["ms"] = max(info["ms"], elapsed_ms)
        if error is not None:
            info["error"] = info["error"] or error
            return
        info["ok"] = True
        info["cached"] = info["cached"] or hit
        got = results or []
        info["count"] += len(got)
        raw_results.extend(got)

    if tasks:
        pool = ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(tasks)))
        submitted: dict[str, float] = {}
        futures: dict = {}
        processed: set = set()
        try:
            for provider, query_text in tasks:
                submitted[provider.name] = time.monotonic()
                futures[pool.submit(run, provider, query_text)] = provider.name

            budget = max(1.0, cfg.search_deadline - (time.monotonic() - t0))
            try:
                for future in as_completed(futures, timeout=budget):
                    processed.add(future)
                    name = futures[future]
                    try:
                        src, results, error, hit = future.result()
                    except Exception as exc:  # noqa: BLE001
                        src, results, error, hit = name, None, f"{type(exc).__name__}: {exc}", False
                    elapsed = round(
                        (time.monotonic() - submitted.get(src, time.monotonic())) * 1000
                    )
                    _record(src, results, error, hit, elapsed)
            except TimeoutError:
                # 总时限到：已完成的照收，未完成的标记超时，不再等
                now = time.monotonic()
                for future, name in futures.items():
                    if future in processed:
                        continue
                    if future.done():
                        try:
                            src, results, error, hit = future.result()
                        except Exception as exc:  # noqa: BLE001
                            src, results, error, hit = (
                                name,
                                None,
                                f"{type(exc).__name__}: {exc}",
                                False,
                            )
                        _record(
                            src,
                            results,
                            error,
                            hit,
                            round((now - submitted.get(src, now)) * 1000),
                        )
                    else:
                        _record(
                            name,
                            None,
                            f"超过总时限 {cfg.search_deadline:.0f}s",
                            False,
                            round((now - submitted.get(name, now)) * 1000),
                        )
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    cache.close()

    used: list[str] = []
    empty: list[str] = []
    debug_info: dict[str, dict] = {}
    for name, info in outcomes.items():
        if info["ok"]:
            record_success(name)
            negative_clear(name)
            used.append(name)
            if info["cached"]:
                cache_hits += 1
            if info["count"] == 0:
                # 源返回 200 但解析不到结果，多半是被限流或改版
                empty.append(name)
            debug_info[name] = {
                "ok": True,
                "count": info["count"],
                "empty": info["count"] == 0,
                "cached": info["cached"],
                "ms": info["ms"],
            }
        else:
            record_failure(name)
            negative_record(name, info["error"] or "未知错误", cfg.negative_ttl)
            errors.append(SourceError(name, info["error"] or "未知错误"))
            debug_info[name] = {"ok": False, "error": info["error"], "ms": info["ms"]}

    position = {name: index for index, name in enumerate(order)}
    used.sort(key=lambda name: position.get(name, len(order)))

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

    if not raw_results and not used:
        raise AllSourcesFailedError(query, errors or [SourceError("all", "无可用搜索源")])

    # 多源可用时限制单源占比，避免聚合退化成单源
    max_per_source = None
    ratio = cfg.max_per_source_ratio
    if len(used) > 1 and 0 < ratio < 1:
        max_per_source = max(1, math.ceil(n * ratio))

    # 需要重排时先融合一个更大的池子，重排后再截断
    fuse_limit = n if not use_rerank else max(n, min(candidate_n, 30))

    fused = fuse(
        raw_results,
        cfg.weights,
        k=cfg.rrf_k,
        max_results=fuse_limit,
        max_per_source=max_per_source,
    )

    if use_rerank and fused:
        fused = rerank_results(fused, query)[:n]
        for index, result in enumerate(fused, 1):
            result.id = index

    elapsed_ms = round((time.monotonic() - t0) * 1000)
    meta = {
        "query": query,
        "queries": queries,
        "results_count": len(fused),
        "raw_count": len(raw_results),
        "candidate_n": candidate_n,
        "rerank": use_rerank,
        "sources_used": used,
        "sources_failed": [e.to_dict() for e in errors],
        "empty_sources": empty,
        "cache_hits": cache_hits,
        "cached": bool(tasks) and cache_hits == len(outcomes),
        "elapsed_ms": elapsed_ms,
        "recency": recency,
        "debug": debug_info,
    }
    return SearchResponse(query=query, results=fused, meta=meta)


def sources_health() -> list[dict]:
    states = health()
    available = set(available_names())
    out = []
    for name in sorted(REGISTRY):
        state = states.get(name, {})
        out.append(
            {
                "name": name,
                "available": name in available,
                "open": state.get("open", False),
                "retry_in": state.get("retry_in", 0.0),
            }
        )
    return out
