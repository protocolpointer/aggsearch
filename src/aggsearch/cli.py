"""命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys

from .config import load_config
from .engine import search, sources_health
from .extract import read_url
from .render import format_for_llm
from .types import AllSourcesFailedError, FetchError, SearchError

EXIT_OK = 0
EXIT_ARGS = 2
EXIT_ALL_FAILED = 3
EXIT_FETCH_FAILED = 4


def _print_response(response, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(response.to_dict(), ensure_ascii=False, indent=2))
        return

    meta = response.meta
    print(
        f'查询：{response.query}    '
        f'结果：{meta["results_count"]} 条（原始 {meta["raw_count"]} 条）    '
        f'耗时：{meta["elapsed_ms"]}ms'
    )
    print(
        "来源："
        + (", ".join(meta["sources_used"]) or "-")
        + (f"    缓存命中 {meta['cache_hits']}" if meta.get("cache_hits") else "")
    )
    if meta["sources_failed"]:
        detail = "; ".join(f'{e["source"]}({e["error"]})' for e in meta["sources_failed"])
        print(f"失败：{detail}")
    if meta.get("empty_sources"):
        print(
            f'疑似异常：{", ".join(meta["empty_sources"])} 返回 0 条结果'
            "（可能被限流或页面结构变化）"
        )
    print()

    if not response.results:
        print("（没有找到结果）")
        return

    for r in response.results:
        sources = "/".join(r.sources or [r.source])
        print(f'{r.id}. {r.title}')
        print(f'   {r.url}')
        head = f'   [{sources}]'
        if r.published:
            head += f' {r.published}'
        if r.snippet:
            head += f'  {r.snippet[:160]}'
        print(head)
        print()


def _cmd_search(args) -> int:
    cfg = load_config(args.config)
    sources = [s.strip() for s in args.sources.split(",") if s.strip()] if args.sources else None
    try:
        response = search(
            args.query,
            max_results=args.max_results,
            sources=sources,
            recency=args.recency,
            lang=args.lang,
            no_cache=args.no_cache,
            expand=args.expand,
            rerank=args.rerank,
            config=cfg,
        )
    except AllSourcesFailedError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        for err in exc.errors:
            print(f"  - {err.source}: {err.error}", file=sys.stderr)
        return EXIT_ALL_FAILED
    except SearchError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_ARGS

    if args.format_for_llm:
        print(format_for_llm(response))
        return EXIT_OK

    _print_response(response, as_json=args.json)
    if args.debug and not args.json:
        print("调试：")
        for name, info in response.meta.get("debug", {}).items():
            print(f"  {name}: {info}")
    return EXIT_OK


def _cmd_read(args) -> int:
    cfg = load_config(args.config)
    try:
        page = read_url(
            args.url,
            max_chars=args.max_chars,
            no_cache=args.no_cache,
            config=cfg,
        )
    except FetchError as exc:
        print(f"抓取失败：{exc}", file=sys.stderr)
        return EXIT_FETCH_FAILED
    except SearchError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_ARGS

    if args.json:
        print(json.dumps(page.to_dict(), ensure_ascii=False, indent=2))
        return EXIT_OK

    print(f"标题：{page.title}")
    print(f"地址：{page.final_url}")
    if page.byline:
        print(f"作者：{page.byline}")
    if page.published:
        print(f"时间：{page.published}")
    print(f"字符：{len(page.text)}{'（已截断）' if page.truncated else ''}"
          f"{'  [缓存]' if page.from_cache else ''}")
    print("-" * 60)
    print(page.text)
    return EXIT_OK


def _cmd_sources(args) -> int:
    rows = sources_health()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return EXIT_OK
    print(f'{"源":<10}{"可用":<8}{"熔断":<8}重试等待')
    for row in rows:
        print(
            f'{row["name"]:<10}'
            f'{"是" if row["available"] else "否":<8}'
            f'{"是" if row["open"] else "否":<8}'
            f'{row["retry_in"]}s'
        )
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aggsearch",
        description="零成本多源聚合搜索（Bing / 搜狗 / 360，可选 SearXNG）",
    )
    parser.add_argument("--config", help="配置文件路径")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("search", help="聚合搜索")
    p.add_argument("query", help="查询词")
    p.add_argument("-n", "--max-results", type=int, default=10, help="返回条数")
    p.add_argument("--sources", help="逗号分隔的源，默认全部启用")
    p.add_argument(
        "--recency",
        choices=["any", "day", "week", "month", "year"],
        default="any",
        help="时效过滤",
    )
    p.add_argument("--lang", default="zh-CN", help="语言偏好")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--no-cache", action="store_true", help="跳过缓存")
    p.add_argument("--expand", action="store_true", help="派生关键词变体，多查询并行检索")
    p.add_argument(
        "--rerank",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="按查询词覆盖率重排（默认跟随配置，当前默认开启）",
    )
    p.add_argument("--format-for-llm", action="store_true", help="输出给大模型的结果块")
    p.add_argument("--debug", action="store_true", help="输出每源调试信息")
    p.set_defaults(func=_cmd_search)

    p = sub.add_parser("read", help="抓取网页正文")
    p.add_argument("url", help="目标 URL")
    p.add_argument("--max-chars", type=int, default=None, help="正文最大字符数")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--no-cache", action="store_true", help="跳过缓存")
    p.set_defaults(func=_cmd_read)

    p = sub.add_parser("sources", help="查看搜索源状态")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=_cmd_sources)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
