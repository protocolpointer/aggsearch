"""RRF 融合与去重测试。"""

from __future__ import annotations

from aggsearch.fusion import fuse
from aggsearch.types import SearchResult


def mk(title, url, source, rank, snippet=""):
    return SearchResult(
        title=title, url=url, source=source, rank=rank, snippet=snippet, sources=[source]
    )


def test_cross_source_duplicate_merges():
    results = [
        mk("asyncio 文档", "https://docs.python.org/3/library/asyncio.html?utm_source=bing", "bing", 1),
        mk("asyncio 文档", "https://docs.python.org/3/library/asyncio.html", "sogou", 2),
        mk("别的页面", "https://example.com/other", "bing", 2),
    ]
    fused = fuse(results, {"bing": 1.0, "sogou": 1.0})
    urls = [r.url for r in fused]
    assert len(fused) == 2
    assert sum(1 for u in urls if "asyncio.html" in u) == 1

    dup = next(r for r in fused if "asyncio.html" in r.url)
    assert set(dup.sources) == {"bing", "sogou"}


def test_same_domain_similar_title_merges():
    results = [
        mk("Python asyncio 模块 - 菜鸟教程", "https://www.runoob.com/a", "bing", 1),
        mk("Python asyncio 模块 — 菜鸟教程", "https://www.runoob.com/b", "sogou", 1),
    ]
    fused = fuse(results, {"bing": 1.0, "sogou": 1.0})
    assert len(fused) == 1


def test_rrf_ranks_consensus_higher():
    """两个源都排第一的结果，分数应高于只在单源排第一的结果。"""
    results = [
        mk("共识结果", "https://example.com/consensus", "bing", 1),
        mk("共识结果", "https://example.com/consensus", "sogou", 1),
        mk("单源第一", "https://example.com/single", "bing", 1),
        mk("单源第二", "https://example.com/second", "sogou", 2),
    ]
    fused = fuse(results, {"bing": 1.0, "sogou": 1.0}, k=60)
    assert fused[0].url.endswith("/consensus")
    assert fused[0].score > fused[1].score


def test_ids_are_sequential_and_sorted():
    results = [
        mk(f"t{i}", f"https://example.com/{i}", "bing", i) for i in range(1, 6)
    ]
    fused = fuse(results, {"bing": 1.0}, max_results=3)
    assert [r.id for r in fused] == [1, 2, 3]
    assert [r.rank for r in fused] == [1, 2, 3]


def test_fuse_skips_empty_fields():
    results = [mk("", "https://example.com/x", "bing", 1), mk("ok", "", "bing", 2)]
    assert fuse(results, {}) == []


def test_weight_affects_order():
    results = [
        mk("bing 第一", "https://example.com/a", "bing", 1),
        mk("sogou 第一", "https://example.com/b", "sogou", 1),
    ]
    heavy_bing = fuse(results, {"bing": 2.0, "sogou": 1.0})
    heavy_sogou = fuse(results, {"bing": 1.0, "sogou": 2.0})
    assert heavy_bing[0].url.endswith("/a")
    assert heavy_sogou[0].url.endswith("/b")


def test_diversity_cap_prevents_single_source_dominance():
    """Bing 第 8 名的 RRF 分会压过 360 第 1 名，必须靠上限强制多样性。"""
    results = [
        mk(f"bing {i}", f"https://example.com/b{i}", "bing", i) for i in range(1, 9)
    ]
    results += [
        mk(f"sogou {i}", f"https://example.com/s{i}", "sogou", i) for i in range(1, 4)
    ]
    fused = fuse(results, {"bing": 1.0, "sogou": 0.9}, max_results=8, max_per_source=6)
    assert len(fused) == 8
    counts = {}
    for r in fused:
        counts[r.source] = counts.get(r.source, 0) + 1
    assert counts.get("bing", 0) <= 6
    assert counts.get("sogou", 0) >= 2
    # 结果仍按分数单调递减
    assert all(fused[i].score >= fused[i + 1].score for i in range(len(fused) - 1))


def test_no_cap_when_source_scarce():
    results = [mk(f"t{i}", f"https://example.com/{i}", "bing", i) for i in range(1, 6)]
    fused = fuse(results, {"bing": 1.0}, max_results=5, max_per_source=3)
    assert len(fused) == 5
