"""正文提取的边界处理：cookie 挑战、JS 渲染页识别。"""

from __future__ import annotations

from aggsearch.extract import (
    _apply_cookie_challenge,
    _clean_byline,
    _looks_js_rendered,
    _truncate,
)


def test_cookie_challenge_is_detected_and_applied():
    html = (
        "<script>document.cookie = 'yxd_token=90dbf4e5; path=/'\n"
        "window.location.href='/faq/1805727.html'</script>"
    )
    assert _apply_cookie_challenge(html, "https://www.php.cn/faq/1805727.html") is True


def test_plain_page_has_no_cookie_challenge():
    assert _apply_cookie_challenge("<html><body>hello</body></html>", "https://e.com/a") is False
    assert _apply_cookie_challenge("", "https://e.com/a") is False


def test_js_rendered_detected_by_marker():
    html = "<html><body>您需要允许该网站执行 JavaScript</body></html>"
    assert _looks_js_rendered(html, "") is True


def test_js_rendered_detected_by_size_with_empty_text():
    html = "<html><script>var x=1</script>" + ("x" * 30_000) + "</html>"
    assert _looks_js_rendered(html, "") is True


def test_static_page_with_text_is_not_flagged():
    body = "这是一段正常正文内容。" * 50
    html = f"<html><body><p>{body}</p></body></html>"
    assert _looks_js_rendered(html, body) is False


def test_small_page_without_text_is_not_flagged():
    """短页面没有正文属于"提取失败"，不是 JS 渲染，报错文案要区分。"""
    assert _looks_js_rendered("<html><body></body></html>", "") is False


def test_truncate_respects_paragraph_boundary():
    text = "第一段内容。\n\n" + "第二段内容。" * 200
    cut, truncated = _truncate(text, 80)
    assert truncated is True
    assert cut.endswith("（已截断）")


def test_truncate_keeps_short_text_intact():
    text = "很短的一段"
    cut, truncated = _truncate(text, 100)
    assert cut == text
    assert truncated is False


def test_byline_rules():
    assert _clean_byline("廖雪峰") == "廖雪峰"
    assert _clean_byline("昵称 昵称 邮箱 邮箱") is None
    assert _clean_byline("x" * 50) is None
    assert _clean_byline("") is None

def test_script_only_page_is_detected_as_js():
    html = '<html><body><script>var a=1;' + ("x" * 3000) + '</script></body></html>'
    assert _looks_js_rendered(html, "") is True


def test_fetch_html_wraps_timeout_as_fetch_error(tmp_path):
    import httpx
    import pytest

    from aggsearch import extract
    from aggsearch.config import Config
    from aggsearch.types import FetchError

    def boom(*args, **kwargs):
        raise httpx.ReadTimeout("timed out")

    original = extract.fetch
    extract.fetch = boom
    try:
        cfg = Config(cache_path=tmp_path / "c.db")
        with pytest.raises(FetchError, match="超时"):
            extract._fetch_html("https://example.com/a", cfg)
    finally:
        extract.fetch = original
