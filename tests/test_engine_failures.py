"""A4：全部源失败时的行为（PRD 验收标准 A4）。"""

from __future__ import annotations

import time

import pytest

from aggsearch import engine
from aggsearch.config import Config
from aggsearch.providers import reset_health
from aggsearch.types import AllSourcesFailedError, SearchResult


class FailingProvider:
    weight = 1.0

    def __init__(self, name: str, message: str = "boom") -> None:
        self.name = name
        self._message = message

    def available(self) -> bool:
        return True

    def configure(self, config) -> None:  # noqa: ANN001
        return None

    def search(self, query, **kwargs):  # noqa: ANN001, ANN003
        raise RuntimeError(f"{self.name} {self._message}")


class WorkingProvider:
    weight = 1.0
    name = "fake_ok"

    def available(self) -> bool:
        return True

    def configure(self, config) -> None:  # noqa: ANN001
        return None

    def search(self, query, **kwargs):  # noqa: ANN001, ANN003
        return [
            SearchResult(
                title="聚合搜索正常工作时的结果标题",
                url="https://example.com/ok",
                snippet="这是一段足够长的摘要，用于验证部分失败时仍能返回结果。",
                source=self.name,
                rank=1,
                sources=[self.name],
            )
        ]


@pytest.fixture(autouse=True)
def _clean_health():
    reset_health()
    yield
    reset_health()


def test_all_sources_failed_carries_every_reason(monkeypatch, tmp_path):
    providers = {name: FailingProvider(name) for name in ("fake_a", "fake_b")}
    monkeypatch.setattr(engine, "make", lambda name: providers[name])
    cfg = Config(
        sources=["fake_a", "fake_b"],
        cache_path=tmp_path / "cache.db",
        cache_enabled=False,
        timeout=1.0,
    )

    started = time.perf_counter()
    with pytest.raises(AllSourcesFailedError) as excinfo:
        engine.search("测试查询", config=cfg)
    elapsed = time.perf_counter() - started

    assert elapsed < 10.0, f"全源失败用了 {elapsed:.1f}s，超过 10s 上限"
    errors = {err.source: err.error for err in excinfo.value.errors}
    assert set(errors) == {"fake_a", "fake_b"}
    assert "RuntimeError" in errors["fake_a"]
    assert "boom" in errors["fake_a"]


def test_partial_failure_still_returns_results(monkeypatch, tmp_path):
    working = WorkingProvider()
    failing = FailingProvider("fake_bad")
    providers = {"fake_ok": working, "fake_bad": failing}
    monkeypatch.setattr(engine, "make", lambda name: providers[name])
    cfg = Config(
        sources=["fake_ok", "fake_bad"],
        cache_path=tmp_path / "cache.db",
        cache_enabled=False,
        timeout=1.0,
    )

    response = engine.search("测试查询", config=cfg)

    assert len(response.results) == 1
    assert response.results[0].url == "https://example.com/ok"
    assert response.meta["sources_used"] == ["fake_ok"]
    failed = {item["source"] for item in response.meta["sources_failed"]}
    assert failed == {"fake_bad"}


def test_all_sources_empty_is_not_an_error(monkeypatch, tmp_path):
    """源正常返回但确实没有结果，不应抛错。"""

    class EmptyProvider(WorkingProvider):
        name = "fake_empty"

        def search(self, query, **kwargs):  # noqa: ANN001, ANN003
            return []

    monkeypatch.setattr(engine, "make", lambda name: EmptyProvider())
    cfg = Config(
        sources=["fake_empty"],
        cache_path=tmp_path / "cache.db",
        cache_enabled=False,
        timeout=1.0,
    )

    response = engine.search("没有任何结果的查询", config=cfg)
    assert response.results == []
    assert response.meta["sources_used"] == ["fake_empty"]
