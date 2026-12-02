"""A5：缓存命中后的延迟（PRD 验收标准 A5，要求 < 50ms）。"""

from __future__ import annotations

import time

import pytest

from aggsearch import engine
from aggsearch.config import Config
from aggsearch.providers import reset_health
from aggsearch.types import SearchResult

CACHE_HIT_BUDGET_MS = 50.0


class FixedProvider:
    name = "fake"
    weight = 1.0

    def available(self) -> bool:
        return True

    def configure(self, config) -> None:  # noqa: ANN001
        return None

    def search(self, query, **kwargs):  # noqa: ANN001, ANN003
        return [
            SearchResult(
                title="聚合搜索缓存命中测试标题",
                url="https://example.com/cache-target",
                snippet="这是一段足够长的摘要内容，用来验证第二次调用是否命中缓存。",
                source=self.name,
                rank=1,
                sources=[self.name],
            )
        ]


@pytest.fixture(autouse=True)
def _clean_state():
    reset_health()
    yield
    reset_health()


def test_second_call_is_served_from_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "make", lambda name: FixedProvider())
    cfg = Config(
        sources=["fake"],
        cache_path=tmp_path / "cache.db",
        cache_enabled=True,
    )

    first = engine.search("缓存测试查询", config=cfg)
    assert first.meta["cache_hits"] == 0
    assert len(first.results) == 1

    started = time.perf_counter()
    second = engine.search("缓存测试查询", config=cfg)
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert second.meta["cache_hits"] == 1
    assert second.meta["cached"] is True
    assert second.results[0].url == first.results[0].url
    assert elapsed_ms < CACHE_HIT_BUDGET_MS, f"缓存命中耗时 {elapsed_ms:.1f}ms，超过 {CACHE_HIT_BUDGET_MS}ms"


def test_no_cache_bypasses_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "make", lambda name: FixedProvider())
    cfg = Config(
        sources=["fake"],
        cache_path=tmp_path / "cache.db",
        cache_enabled=True,
    )

    engine.search("缓存测试查询", config=cfg)
    bypassed = engine.search("缓存测试查询", no_cache=True, config=cfg)
    assert bypassed.meta["cache_hits"] == 0


def test_different_query_misses_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "make", lambda name: FixedProvider())
    cfg = Config(
        sources=["fake"],
        cache_path=tmp_path / "cache.db",
        cache_enabled=True,
    )

    engine.search("查询甲", config=cfg)
    other = engine.search("查询乙", config=cfg)
    assert other.meta["cache_hits"] == 0
