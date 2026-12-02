"""URL 归一化与 SSRF 校验测试。"""

from __future__ import annotations

from aggsearch.normalize import canonical_url, check_fetchable, title_key


def test_canonical_strips_tracking_params():
    url = "https://example.com/post?id=3&utm_source=wechat&spm=a1b2&from=timeline"
    assert canonical_url(url) == "https://example.com/post?id=3"


def test_canonical_normalizes_case_and_slash():
    assert canonical_url("HTTP://Example.COM/Path/") == "http://example.com/Path"
    assert canonical_url("https://example.com/") == "https://example.com/"


def test_canonical_drops_fragment_and_default_port():
    assert canonical_url("https://example.com/a#top") == "https://example.com/a"
    assert canonical_url("https://example.com:443/a") == "https://example.com/a"


def test_canonical_sorts_query():
    a = canonical_url("https://example.com/s?b=2&a=1")
    b = canonical_url("https://example.com/s?a=1&b=2")
    assert a == b


def test_same_page_different_sources_collapse():
    a = canonical_url("https://docs.python.org/3/library/asyncio.html?utm_source=bing")
    b = canonical_url("https://docs.python.org/3/library/asyncio.html/")
    assert a == b


def test_check_fetchable_rejects_non_http():
    for bad in (
        "file:///etc/passwd",
        "ftp://example.com/x",
        "javascript:alert(1)",
        "",
    ):
        ok, _ = check_fetchable(bad)
        assert not ok, bad


def test_check_fetchable_rejects_private_targets():
    for bad in (
        "http://127.0.0.1:8080/admin",
        "http://localhost/x",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://[::1]/",
    ):
        ok, reason = check_fetchable(bad)
        assert not ok, f"{bad} 应被拒绝（{reason}）"


def test_check_fetchable_allows_public():
    ok, reason = check_fetchable("https://example.com/")
    assert ok, reason


def test_title_key_strips_punctuation():
    assert title_key("Python asyncio 模块 - 菜鸟教程") == title_key("python asyncio 模块 — 菜鸟教程")
