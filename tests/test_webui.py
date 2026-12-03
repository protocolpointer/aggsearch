"""测试台的路由测试：不访问外网，只验证 HTTP 契约。"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from urllib.parse import quote

import pytest

from aggsearch.webui import Handler


@pytest.fixture()
def base_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def test_index_serves_page(base_url):
    status, body = get(base_url + "/")
    assert status == 200
    assert "aggsearch 测试台" in body
    assert "/api/search" in body
    # 页面必须自带样式和脚本，不依赖外部 CDN
    assert "<style>" in body and "<script>" in body


def test_sources_api(base_url):
    status, body = get(base_url + "/api/sources")
    assert status == 200
    payload = json.loads(body)
    assert payload["ok"] is True
    assert isinstance(payload["sources"], list)
    for item in payload["sources"]:
        assert {"name", "available", "open", "retry_in"} <= set(item)


def test_empty_query_is_rejected(base_url):
    status, body = get(base_url + "/api/search?q=")
    assert status == 400
    payload = json.loads(body)
    assert payload["ok"] is False
    assert "查询词" in payload["error"]


def test_read_requires_url(base_url):
    status, body = get(base_url + "/api/read")
    assert status == 400
    assert json.loads(body)["ok"] is False


def test_unknown_path_returns_404(base_url):
    status, body = get(base_url + "/does-not-exist")
    assert status == 404
    assert json.loads(body)["ok"] is False


def test_read_rejects_private_address(base_url):
    """SSRF 防护在页面这一层同样生效。"""
    status, body = get(base_url + "/api/read?url=" + quote("http://127.0.0.1:9/admin"))
    assert status in (400, 502)
    assert json.loads(body)["ok"] is False
