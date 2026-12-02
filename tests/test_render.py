"""给大模型的渲染格式测试。"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from aggsearch.render import format_for_llm, render_result
from aggsearch.types import SearchResponse, SearchResult


def mk(i, title, url, snippet="摘要", source="bing"):
    return SearchResult(id=i, title=title, url=url, snippet=snippet, source=source, rank=i)


def test_format_is_valid_xml():
    resp = SearchResponse(
        query="q",
        results=[mk(1, "标题 & <特殊>", "https://example.com/a?x=1&y=2")],
        meta={},
    )
    text = format_for_llm(resp)
    root = ET.fromstring(f"<root>{text}</root>")
    assert root.find(".//web_result") is not None
    assert root.find(".//web_result_set").get("count") == "1"


def test_url_attribute_preserved():
    r = mk(1, "t", 'https://example.com/a?x=1&y="2"')
    node = ET.fromstring(f"<root>{render_result(r)}</root>").find("web_result")
    assert node.get("url") == r.url
    assert node.get("id") == "1"
    assert node.get("source") == "bing"


def test_empty_results_still_valid():
    resp = SearchResponse(query="q", results=[], meta={})
    text = format_for_llm(resp)
    ET.fromstring(f"<root>{text}</root>")


def test_snippet_truncated():
    r = mk(1, "t", "https://example.com/a", snippet="x" * 1000)
    out = render_result(r, max_snippet=100)
    assert "x" * 100 + "…" in out
    assert len(out) < 400
