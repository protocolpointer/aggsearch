"""中转链接识别与解包测试。"""

from __future__ import annotations

from aggsearch.resolve import extract_redirect_html, is_wrapped


def test_is_wrapped_detects_known_patterns():
    assert is_wrapped("https://www.sogou.com/link?url=abc")
    assert is_wrapped("https://www.so.com/link?m=abc")
    assert is_wrapped("https://www.bing.com/ck/a?!=&u=abc")
    assert is_wrapped("https://cn.bing.com/ck/a?x=1")


def test_is_wrapped_false_for_normal_urls():
    for url in (
        "https://docs.python.org/3/library/asyncio.html",
        "https://blog.csdn.net/x/article/details/1",
        "https://sogou.com.cn/news",
    ):
        assert not is_wrapped(url), url


def test_extract_js_redirect():
    html = '<script>window.location.replace("https://m.zpedu.com/it/ityw/38680.html")</script>'
    assert extract_redirect_html(html) == "https://m.zpedu.com/it/ityw/38680.html"


def test_extract_meta_refresh():
    html = "<meta http-equiv=\"refresh\" content=\"0;URL='https://example.com/a'\">"
    assert extract_redirect_html(html) == "https://example.com/a"


def test_extract_returns_none_when_absent():
    assert extract_redirect_html("<html><body>没有跳转</body></html>") is None
    assert extract_redirect_html("") is None


def test_extract_ignores_non_http_targets():
    assert extract_redirect_html('<script>window.location.replace("javascript:void(0)")</script>') is None
