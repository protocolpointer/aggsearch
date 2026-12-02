"""SearXNG 源测试：用本地假服务验证 JSON 协议，不依赖 Docker。"""

from __future__ import annotations

import http.server
import json
import threading

import pytest

from aggsearch.providers.searxng import SearxngProvider

PAYLOAD = {
    "query": "test",
    "results": [
        {
            "url": "https://example.com/a",
            "title": "示例文章 A",
            "content": "这是摘要",
            "engine": "google",
        },
        {
            "url": "https://example.com/b",
            "title": "示例文章 B",
            "content": "另一条摘要",
            "engines": ["bing", "duckduckgo"],
        },
        {"url": "", "title": "坏数据"},
    ],
}


class _Handler(http.server.BaseHTTPRequestHandler):
    body: bytes = b""
    content_type = "application/json"

    def do_GET(self):  # noqa: N802 - 标准库接口
        self.send_response(200)
        self.send_header("Content-Type", self.content_type)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):  # noqa: A003 - 静默测试日志
        return


@pytest.fixture()
def fake_searxng():
    _Handler.body = json.dumps(PAYLOAD).encode("utf-8")
    _Handler.content_type = "application/json"
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class _Cfg:
    def __init__(self, url):
        self.searxng_url = url


def test_parses_searxng_json(fake_searxng):
    provider = SearxngProvider()
    provider.configure(_Cfg(fake_searxng))
    assert provider.available()

    results = provider.search("test", max_results=5)
    assert len(results) == 2  # 空 URL 的记录被丢弃
    assert results[0].title == "示例文章 A"
    assert results[0].source == "searxng"
    assert results[0].snippet == "这是摘要"
    assert "searx:google" in results[0].sources
    assert results[1].rank == 2


def test_unavailable_without_url(monkeypatch):
    monkeypatch.delenv("AGGSEARCH_SEARXNG_URL", raising=False)
    provider = SearxngProvider()
    provider.configure(_Cfg(None))
    assert not provider.available()


def test_html_response_raises_clear_error(fake_searxng):
    """SearXNG 没开 json 格式时返回 HTML，应给出可操作的报错。"""
    _Handler.body = b"<html><body>results</body></html>"
    _Handler.content_type = "text/html"
    provider = SearxngProvider()
    provider.configure(_Cfg(fake_searxng))

    with pytest.raises(RuntimeError, match="format|JSON"):
        provider.search("test")
