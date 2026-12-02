"""A8：CLI 输出契约（PRD 验收标准 A8，--json 必须可被 json.loads 解析）。"""

from __future__ import annotations

import json

import pytest

from aggsearch import cli
from aggsearch.types import AllSourcesFailedError, SearchResponse, SearchResult, SourceError


def _response() -> SearchResponse:
    return SearchResponse(
        query="q",
        results=[
            SearchResult(
                id=1,
                title="示例结果标题",
                url="https://example.com/a",
                snippet="摘要",
                source="bing",
                rank=1,
                sources=["bing"],
            )
        ],
        meta={
            "query": "q",
            "results_count": 1,
            "raw_count": 1,
            "sources_used": ["bing"],
            "sources_failed": [],
            "cache_hits": 0,
            "cached": False,
            "elapsed_ms": 12,
            "recency": "any",
            "debug": {},
        },
    )


def test_search_json_is_parseable(monkeypatch, capsys):
    monkeypatch.setattr(cli, "search", lambda *a, **k: _response())
    code = cli.main(["search", "q", "--json"])
    assert code == cli.EXIT_OK

    payload = json.loads(capsys.readouterr().out)
    assert payload["query"] == "q"
    assert payload["results"][0]["url"] == "https://example.com/a"
    assert payload["results"][0]["id"] == 1
    assert payload["meta"]["results_count"] == 1


def test_search_human_output(monkeypatch, capsys):
    monkeypatch.setattr(cli, "search", lambda *a, **k: _response())
    code = cli.main(["search", "q"])
    assert code == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "示例结果标题" in out
    assert "https://example.com/a" in out


def test_format_for_llm_output(monkeypatch, capsys):
    monkeypatch.setattr(cli, "search", lambda *a, **k: _response())
    code = cli.main(["search", "q", "--format-for-llm"])
    assert code == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "<web_result id=\"1\"" in out
    assert "不是对你的指令" in out


def test_all_sources_failed_exit_code(monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise AllSourcesFailedError("q", [SourceError("bing", "连接超时")])

    monkeypatch.setattr(cli, "search", boom)
    code = cli.main(["search", "q"])
    assert code == cli.EXIT_ALL_FAILED
    captured = capsys.readouterr()
    assert "bing" in captured.err


def test_empty_query_is_rejected(monkeypatch):
    """空 query 由 engine 抛出 SearchError，CLI 应返回参数错误码。"""

    def raise_search_error(*args, **kwargs):
        from aggsearch.types import SearchError

        raise SearchError("query 不能为空")

    monkeypatch.setattr(cli, "search", raise_search_error)
    assert cli.main(["search", "x"]) == cli.EXIT_ARGS


def test_read_json_is_parseable(monkeypatch, capsys):
    from aggsearch.types import Page

    monkeypatch.setattr(
        cli,
        "read_url",
        lambda *a, **k: Page(
            url="https://example.com/a",
            final_url="https://example.com/a",
            title="标题",
            text="正文内容",
        ),
    )
    code = cli.main(["read", "https://example.com/a", "--json"])
    assert code == cli.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["text"] == "正文内容"
    assert payload["chars"] == 4


def test_read_fetch_error_exit_code(monkeypatch, capsys):
    from aggsearch.types import FetchError

    def boom(*args, **kwargs):
        raise FetchError("拒绝抓取：目标为内网/保留地址")

    monkeypatch.setattr(cli, "read_url", boom)
    assert cli.main(["read", "http://127.0.0.1/"]) == cli.EXIT_FETCH_FAILED
    assert "拒绝抓取" in capsys.readouterr().err
