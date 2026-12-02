"""检查一个 SearXNG 实例是否可供 aggsearch 使用。

用法：
    python scripts/check_searxng.py
    python scripts/check_searxng.py --url http://127.0.0.1:8080
"""

from __future__ import annotations

import argparse
import os
import sys
from types import SimpleNamespace

import httpx

from aggsearch.providers.searxng import SearxngProvider


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SearXNG 连通性与 JSON 协议自检")
    parser.add_argument(
        "--url",
        default=None,
        help="SearXNG 地址，默认取 AGGSEARCH_SEARXNG_URL 或 http://127.0.0.1:8080",
    )
    parser.add_argument("-n", "--max-results", type=int, default=5)
    parser.add_argument("query", nargs="?", default="python asyncio")
    args = parser.parse_args(argv)

    base = (args.url or os.environ.get("AGGSEARCH_SEARXNG_URL") or "http://127.0.0.1:8080").rstrip("/")
    print(f"目标: {base}")
    print(f"查询: {args.query}\n")

    # 1) 连通性
    try:
        resp = httpx.get(
            f"{base}/search",
            params={"q": args.query, "format": "json"},
            timeout=10.0,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] 无法连接: {type(exc).__name__}: {exc}")
        return 1

    print(f"[ OK ] HTTP {resp.status_code}")
    if resp.status_code != 200:
        print("[FAIL] 非 200 响应，检查容器状态与端口映射")
        return 1

    # 2) JSON 协议
    content_type = resp.headers.get("content-type", "?")
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        print(f"[FAIL] 返回的不是 JSON（content-type={content_type}）")
        print("       → 检查 deploy/searxng/settings.yml 的 search.formats 是否包含 json")
        print(f"       → 响应开头: {resp.text[:120]!r}")
        return 1

    raw_count = len(data.get("results") or [])
    print(f"[ OK ] JSON 解析成功，results={raw_count}")

    # 3) 用 aggsearch 的 provider 再解析一次，确认字段映射没问题
    provider = SearxngProvider()
    provider.configure(SimpleNamespace(searxng_url=base))
    try:
        results = provider.search(args.query, max_results=args.max_results)
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] provider 解析失败: {type(exc).__name__}: {exc}")
        return 1

    print(f"[ OK ] provider 解析出 {len(results)} 条\n")
    for item in results:
        engines = "/".join(item.sources[1:]) or "-"
        print(f"  {item.rank}. {item.title[:60]}")
        print(f"     {item.url[:100]}")
        print(f"     引擎: {engines}")

    print("\n结论：SearXNG 可用于 aggsearch。设置环境变量即可启用：")
    print(f"  export AGGSEARCH_SEARXNG_URL={base}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
