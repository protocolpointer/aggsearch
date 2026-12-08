"""P0 修复的回归测试：SSRF 重定向、未知源、熔断持久化。"""

from __future__ import annotations

import http.server
import threading

import pytest

from aggsearch import search
from aggsearch.breaker import BreakerStore
from aggsearch.config import Config
from aggsearch.http import fetch
from aggsearch.providers import reset_health
from aggsearch.types import AllSourcesFailedError, FetchError, SearchError


class _Target(http.server.BaseHTTPRequestHandler):
    body = b"INTERNAL-SECRET-DATA"

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):  # noqa: A003
        return


class _Redirector(http.server.BaseHTTPRequestHandler):
    target = ""

    def do_GET(self):  # noqa: N802
        self.send_response(302)
        self.send_header("Location", self.target)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):  # noqa: A003
        return


@pytest.fixture()
def local_servers():
    target = http.server.HTTPServer(("127.0.0.1", 0), _Target)
    redirector = http.server.HTTPServer(("127.0.0.1", 0), _Redirector)
    for server in (target, redirector):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield target.server_address[1], redirector.server_address[1]
    finally:
        for server in (target, redirector):
            server.shutdown()
            server.server_close()


def test_redirect_to_metadata_address_is_blocked(local_servers):
    """入口合法但 302 到 169.254.169.254（云元数据）必须被拒。"""
    _target_port, redirect_port = local_servers
    _Redirector.target = "http://169.254.169.254/latest/meta-data/"

    with pytest.raises(FetchError, match="重定向到不允许的地址"):
        fetch(f"http://127.0.0.1:{redirect_port}/go", timeout=5)


def test_redirect_to_private_address_is_blocked(local_servers):
    target_port, redirect_port = local_servers
    _Redirector.target = f"http://127.0.0.1:{target_port}/secret"

    with pytest.raises(FetchError, match="重定向到不允许的地址"):
        fetch(f"http://127.0.0.1:{redirect_port}/go", timeout=5)


def test_redirect_followed_when_validation_disabled(local_servers):
    """显式关闭校验时仍可跟随（供内部调用方使用）。"""
    target_port, redirect_port = local_servers
    _Redirector.target = f"http://127.0.0.1:{target_port}/secret"

    result = fetch(
        f"http://127.0.0.1:{redirect_port}/go", timeout=5, validate_redirects=False
    )
    assert result.status == 200
    assert result.text == "INTERNAL-SECRET-DATA"


def test_unknown_source_raises_search_error(tmp_path):
    cfg = Config(
        sources=["nope"], cache_path=tmp_path / "cache.db", cache_enabled=False
    )
    with pytest.raises(SearchError, match="未知搜索源"):
        search("测试", config=cfg)


def test_cli_unknown_source_exits_with_arg_error(monkeypatch, tmp_path, capsys):
    from aggsearch import cli

    monkeypatch.setenv("AGGSEARCH_CACHE", str(tmp_path / "cache.db"))
    monkeypatch.setenv("AGGSEARCH_NO_CACHE", "1")
    code = cli.main(["search", "测试", "--sources", "nope"])
    assert code == cli.EXIT_ARGS
    assert "未知搜索源" in capsys.readouterr().err


def test_breaker_store_roundtrip(tmp_path):
    path = tmp_path / "breaker.db"
    first = BreakerStore(path)
    first.save({"bing": {"fails": 2.0, "open_until": 1_800_000_000.0}})
    first.close()

    second = BreakerStore(path)
    state = second.load()
    second.close()

    assert state["bing"]["fails"] == 2.0
    assert state["bing"]["open_until"] == 1_800_000_000.0


class _FailingProvider:
    weight = 1.0
    name = "fake_fail"

    def available(self) -> bool:
        return True

    def configure(self, config) -> None:  # noqa: ANN001
        return None

    def search(self, query, **kwargs):  # noqa: ANN001, ANN003
        raise RuntimeError("boom")


def test_engine_persists_breaker_after_failure(monkeypatch, tmp_path):
    from aggsearch import engine

    reset_health()
    monkeypatch.setattr(engine, "make", lambda name: _FailingProvider())
    cfg = Config(
        sources=["fake_fail"],
        cache_path=tmp_path / "cache.db",
        cache_enabled=True,
        timeout=1.0,
    )

    with pytest.raises(AllSourcesFailedError):
        search("测试", config=cfg)

    store = BreakerStore(cfg.cache_path)
    state = store.load()
    store.close()
    assert "fake_fail" in state
    assert state["fake_fail"]["fails"] >= 1
    reset_health()


def test_persisted_breaker_skips_source_in_new_process(monkeypatch, tmp_path):
    """模拟新进程：只有落盘状态，没有内存状态。"""
    from aggsearch import engine

    path = tmp_path / "cache.db"
    import time

    store = BreakerStore(path)
    store.save({"fake_fail": {"fails": 0.0, "open_until": time.time() + 300}})
    store.close()

    reset_health()
    monkeypatch.setattr(engine, "make", lambda name: _FailingProvider())
    cfg = Config(sources=["fake_fail"], cache_path=path, cache_enabled=True, timeout=1.0)

    # 源处于熔断中且没有其他源可用 → 应报"无可用搜索源"，而不是真的去请求
    with pytest.raises(AllSourcesFailedError) as excinfo:
        search("测试", config=cfg)
    reasons = {err.source: err.error for err in excinfo.value.errors}
    assert "熔断" in reasons.get("fake_fail", "")
    reset_health()
