"""P2 健壮性测试：失败负缓存、全局时限、网络重试、页面并发上限。"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import httpx
import pytest

from aggsearch import engine
from aggsearch.config import Config
from aggsearch.providers import reset_health
from aggsearch.types import AllSourcesFailedError, SearchResult


@pytest.fixture(autouse=True)
def _clean():
    reset_health()
    yield
    reset_health()


class _CountingFailure:
    weight = 1.0
    name = "fake_neg"
    calls = 0

    def available(self) -> bool:
        return True

    def configure(self, config) -> None:  # noqa: ANN001
        return None

    def search(self, query, **kwargs):  # noqa: ANN001, ANN003
        _CountingFailure.calls += 1
        raise RuntimeError("boom")


def test_failed_source_is_skipped_by_negative_cache(monkeypatch, tmp_path):
    _CountingFailure.calls = 0
    monkeypatch.setattr(engine, "make", lambda name: _CountingFailure())
    cfg = Config(
        sources=["fake_neg"],
        cache_path=tmp_path / "c.db",
        cache_enabled=False,
        timeout=1.0,
        negative_ttl=60,
    )

    with pytest.raises(AllSourcesFailedError):
        engine.search("查询一", config=cfg)
    assert _CountingFailure.calls == 1

    # 第二次应直接跳过，不再真的请求
    with pytest.raises(AllSourcesFailedError) as excinfo:
        engine.search("查询二", config=cfg)
    assert _CountingFailure.calls == 1
    reasons = {err.source: err.error for err in excinfo.value.errors}
    assert "跳过" in reasons["fake_neg"]


def test_negative_cache_expires(tmp_path):
    from aggsearch.providers import negative_record, negative_skip

    negative_record("demo", "boom", 0.05)
    assert negative_skip("demo", 0.05) == "boom"
    time.sleep(0.08)
    assert negative_skip("demo", 0.05) is None


class _SlowProvider:
    weight = 1.0
    name = "fake_slow"

    def available(self) -> bool:
        return True

    def configure(self, config) -> None:  # noqa: ANN001
        return None

    def search(self, query, **kwargs):  # noqa: ANN001, ANN003
        time.sleep(1.5)
        return [
            SearchResult(
                title="迟到的结果标题",
                url="https://example.com/slow",
                snippet="这条结果不该出现在最终输出里。",
                source=self.name,
                rank=1,
                sources=[self.name],
            )
        ]


def test_global_deadline_marks_slow_source_as_failed(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "make", lambda name: _SlowProvider())
    cfg = Config(
        sources=["fake_slow"],
        cache_path=tmp_path / "c.db",
        cache_enabled=False,
        timeout=5.0,
        search_deadline=0.3,
    )

    started = time.perf_counter()
    with pytest.raises(AllSourcesFailedError) as excinfo:
        engine.search("慢查询", config=cfg)
    elapsed = time.perf_counter() - started

    assert elapsed < 1.2, f"总时限没生效，耗时 {elapsed:.2f}s"
    reasons = {err.source: err.error for err in excinfo.value.errors}
    assert "超过总时限" in reasons["fake_slow"]


# --- 网络重试 ---

class _FakeResponse:
    status_code = 200
    headers = {"content-type": "text/plain; charset=utf-8"}
    url = httpx.URL("http://example.com/x")

    def iter_bytes(self):
        yield b"ok"


class _FakeStream:
    def __init__(self, response=None, error=None):
        self._response = response
        self._error = error

    def __enter__(self):
        if self._error is not None:
            raise self._error
        return self._response

    def __exit__(self, *args):
        return False


class _FlakyClient:
    def __init__(self, failures: int):
        self.failures = failures
        self.calls = 0

    def stream(self, *args, **kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            return _FakeStream(error=httpx.ConnectError("connection refused"))
        return _FakeStream(response=_FakeResponse())


def test_fetch_retries_connection_error(monkeypatch):
    import aggsearch.http as http

    client = _FlakyClient(failures=1)
    monkeypatch.setattr(http, "get_client", lambda proxy=None: client)

    result = http.fetch("http://example.com/x", retries=1, rate_limit=False)
    assert result.text == "ok"
    assert client.calls == 2


def test_fetch_gives_up_after_retries(monkeypatch):
    import aggsearch.http as http

    client = _FlakyClient(failures=5)
    monkeypatch.setattr(http, "get_client", lambda proxy=None: client)

    with pytest.raises(Exception, match="网络错误"):
        http.fetch("http://example.com/x", retries=1, rate_limit=False)
    assert client.calls == 2


# --- 页面并发上限 ---

@pytest.fixture()
def base_url():
    from aggsearch.webui import Handler

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_webui_rejects_when_all_slots_taken(base_url):
    from aggsearch import webui

    for _ in range(3):
        webui._search_slots.acquire()
    try:
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(base_url + "/api/search?q=test", timeout=5)
        assert excinfo.value.code == 429
        payload = json.loads(excinfo.value.read().decode("utf-8"))
        assert payload["ok"] is False
    finally:
        for _ in range(3):
            webui._search_slots.release()
