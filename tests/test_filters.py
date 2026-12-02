"""结果过滤测试。"""

from __future__ import annotations

from aggsearch.extract import _clean_byline
from aggsearch.filters import clean_result, clean_results
from aggsearch.types import SearchResult


def mk(title="正常标题", url="https://example.com/post", snippet="这是一段正常的摘要内容。"):
    return SearchResult(title=title, url=url, snippet=snippet, source="bing", rank=1)


def test_keeps_normal_result():
    r = clean_result(mk())
    assert r is not None
    assert r.title == "正常标题"
    assert r.snippet


def test_drops_aggregator_pages():
    for url in (
        "https://tv.360kan.com/s?q=python",
        "https://www.so.com/s?q=python",
        "https://www.sogou.com/web?query=python",
    ):
        assert clean_result(mk(url=url)) is None, url


def test_drops_short_title():
    assert clean_result(mk(title="abc")) is None


def test_drops_non_http_url():
    assert clean_result(mk(url="javascript:void(0)")) is None


def test_css_snippet_is_removed_but_result_kept():
    r = clean_result(
        mk(snippet=".g-figure-list li{height:231px}#mohe-short_video .mh-title{display:block}")
    )
    assert r is not None
    assert r.snippet == ""


def test_clean_results_filters_list():
    items = [mk(), mk(url="https://www.so.com/s?q=x"), mk(title="ok 标题")]
    assert len(clean_results(items)) == 2

# --- 作者字段清洗 ---
def test_byline_rejects_template_text():
    assert _clean_byline("昵称 昵称 邮箱 邮箱 引用地址 引用地址") is None
    assert _clean_byline("版权所有 2024") is None
    assert _clean_byline("x" * 60) is None


def test_byline_keeps_normal_name():
    assert _clean_byline("廖雪峰") == "廖雪峰"
    assert _clean_byline(None) is None
