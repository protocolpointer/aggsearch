"""解析器离线测试：用真实 SERP 快照作为 fixture，不需要网络。"""

from __future__ import annotations

from pathlib import Path

import pytest

from aggsearch.providers.bing import BingProvider
from aggsearch.providers.so360 import So360Provider
from aggsearch.providers.sogou import SogouProvider

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8", errors="replace")


@pytest.fixture(scope="module")
def bing_html() -> str:
    return load("bing.html")


@pytest.fixture(scope="module")
def sogou_html() -> str:
    return load("sogou.html")


@pytest.fixture(scope="module")
def so360_html() -> str:
    return load("so360.html")


def _assert_well_formed(results, source: str) -> None:
    assert len(results) >= 5, f"{source} 解析结果过少：{len(results)}"
    for r in results:
        assert r.title.strip(), f"{source} 存在空标题"
        assert r.url.startswith("http"), f"{source} 非法 URL: {r.url}"
        assert r.source == source
        assert r.rank >= 1
    # 排名应当连续
    assert [r.rank for r in results] == list(range(1, len(results) + 1))


def test_bing_parse(bing_html):
    results = BingProvider.parse(bing_html, max_results=10)
    _assert_well_formed(results, "bing")
    assert any("runoob" in r.url for r in results)
    assert all("bing.com/ck/" not in r.url for r in results)
    assert any(r.snippet for r in results)


def test_sogou_parse(sogou_html):
    results = SogouProvider.parse(sogou_html, max_results=10)
    _assert_well_formed(results, "sogou")
    assert any("python.org" in r.url for r in results)
    assert any(r.snippet for r in results)


def test_so360_parse(so360_html):
    results = So360Provider.parse(so360_html, max_results=10)
    _assert_well_formed(results, "so360")
    # 必须拿到 data-mdurl 里的真实地址，而不是 so.com 跳转链接
    assert all("so.com/link" not in r.url for r in results)
    assert any("python.org" in r.url for r in results)


def test_parse_respects_max_results(bing_html):
    assert len(BingProvider.parse(bing_html, max_results=3)) == 3


def test_parse_empty_html():
    assert BingProvider.parse("") == []
    assert SogouProvider.parse("<html></html>") == []
    assert So360Provider.parse("<html></html>") == []
