"""P1 质量优化测试：查询改写、重排、跨站去重、摘要清洗、多查询检索。"""

from __future__ import annotations

import pytest

from aggsearch import engine
from aggsearch.config import Config
from aggsearch.fusion import fuse
from aggsearch.providers import reset_health
from aggsearch.providers.so360 import _clean_snippet
from aggsearch.rerank import coverage, rerank
from aggsearch.rewriters import keyword_variants
from aggsearch.types import SearchResult


def mk(title, url, source="bing", rank=1, snippet="摘要", score=0.0):
    return SearchResult(
        title=title,
        url=url,
        source=source,
        rank=rank,
        snippet=snippet,
        score=score,
        sources=[source],
    )


# --- 查询改写 ---

def test_keyword_variants_strips_question_words():
    assert keyword_variants("python asyncio 怎么用") == ["python asyncio 用"]
    assert keyword_variants("今天天气如何") == ["今天天气"]


def test_keyword_variants_returns_empty_when_nothing_to_strip():
    assert keyword_variants("python asyncio") == []
    assert keyword_variants("") == []
    assert keyword_variants("？") == []


# --- 重排 ---

def test_coverage_counts_query_terms():
    assert coverage("asyncio 教程", "python asyncio 教程大全") == 1.0
    assert coverage("asyncio 教程", "python 教程") == 0.5
    assert coverage("", "任意文本") == 0.0


def test_rerank_lifts_matching_result():
    low = mk("完全无关的内容", "https://e.com/1", rank=1, score=0.05)
    high = mk("asyncio 教程详解", "https://e.com/2", rank=2, score=0.04)
    out = rerank([low, high], "asyncio 教程")
    assert out[0].url == "https://e.com/2"
    assert [r.id for r in out] == [1, 2]


# --- 跨站转载去重 ---

def test_cross_host_same_title_merges():
    a = mk("Python asyncio 模块详解", "https://a.com/x", "bing", 1)
    b = mk("Python asyncio 模块详解", "https://b.com/y", "sogou", 2)
    merged = fuse([a, b], {})
    assert len(merged) == 1
    assert set(merged[0].sources) == {"bing", "sogou"}


def test_cross_host_short_title_not_merged():
    a = mk("首页", "https://a.com/x", "bing", 1)
    b = mk("首页", "https://b.com/y", "sogou", 2)
    assert len(fuse([a, b], {})) == 2


# --- 360 摘要清洗 ---

def test_clean_snippet_strips_site_and_buttons():
    assert _clean_snippet("正文内容blog.csdn.net") == "正文内容"
    assert _clean_snippet("正文内容反馈") == "正文内容"
    assert _clean_snippet("") == ""


# --- 多查询检索 ---

class _EchoProvider:
    weight = 1.0
    name = "fake"
    calls: list[str] = []

    def available(self) -> bool:
        return True

    def configure(self, config) -> None:  # noqa: ANN001
        return None

    def search(self, query, **kwargs):  # noqa: ANN001, ANN003
        _EchoProvider.calls.append(query)
        index = len(_EchoProvider.calls)
        # 用不同域名，避免触发"同域标题相似"合并，测的是多查询确实跑了两次
        return [
            SearchResult(
                title=f"关于 {query} 的结果 {index}",
                url=f"https://site{index}.com/r{index}",
                snippet="这是一段足够长的摘要内容，用于验证多查询检索。",
                source=self.name,
                rank=1,
                sources=[self.name],
            )
        ]


@pytest.fixture(autouse=True)
def _clean():
    reset_health()
    _EchoProvider.calls = []
    yield
    reset_health()


def test_expand_runs_extra_queries(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "make", lambda name: _EchoProvider())
    cfg = Config(
        sources=["fake"], cache_path=tmp_path / "c.db", cache_enabled=False, timeout=1.0
    )

    response = engine.search("python asyncio 怎么用", expand=True, config=cfg)

    assert response.meta["queries"] == ["python asyncio 怎么用", "python asyncio 用"]
    assert len(_EchoProvider.calls) == 2
    assert len(response.results) == 2


def test_no_expand_runs_single_query(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "make", lambda name: _EchoProvider())
    cfg = Config(
        sources=["fake"], cache_path=tmp_path / "c.db", cache_enabled=False, timeout=1.0
    )

    response = engine.search("python asyncio", config=cfg)

    assert response.meta["queries"] == ["python asyncio"]
    assert len(_EchoProvider.calls) == 1


def test_candidate_pool_is_larger_than_result_count(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "make", lambda name: _EchoProvider())
    cfg = Config(
        sources=["fake"], cache_path=tmp_path / "c.db", cache_enabled=False, timeout=1.0
    )

    response = engine.search("python asyncio", max_results=5, config=cfg)
    assert response.meta["candidate_n"] == 10
