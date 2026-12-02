"""验收脚本：PRD 第 10 节的网络相关项（A2 搜索延迟、A6 正文抓取成功率）。

这两项依赖真实网络，不进 CI。用法：

    python scripts/acceptance.py                  # 跑全部
    python scripts/acceptance.py --search-runs 20 --pages 20
    python scripts/acceptance.py --skip-pages     # 只测延迟

退出码：全部通过 0，任一失败 1。
"""

from __future__ import annotations

import argparse
import sys
import time

from aggsearch import read_url, search
from aggsearch.types import FetchError, SearchError

QUERIES = [
    "python asyncio 教程",
    "RAG 检索增强生成 原理",
    "向量数据库 选型对比",
    "docker compose healthcheck 写法",
    "windows 长路径 启用方法",
]

SEARCH_P95_LIMIT_MS = 4000
PAGE_SUCCESS_RATE_LIMIT = 0.8
MIN_PAGE_CHARS = 200


def _classify(message: str) -> str:
    """把 FetchError 的文案归类，便于统计失败原因分布。"""
    if "JavaScript" in message:
        return "js_required"
    if message.startswith("HTTP"):
        return "http_error"
    if "超时" in message or "网络错误" in message:
        return "network"
    return "extract_failed"


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    pos = (len(ordered) - 1) * (p / 100.0)
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def bench_search(runs: int) -> bool:
    print(f"== A2 搜索延迟（{runs} 次，未命中缓存）==")
    times: list[float] = []
    failures = 0
    for i in range(runs):
        query = QUERIES[i % len(QUERIES)]
        started = time.perf_counter()
        try:
            response = search(query, max_results=8, no_cache=True)
        except SearchError as exc:
            failures += 1
            print(f"  run {i + 1:2}: 失败 {exc}")
            continue
        elapsed = (time.perf_counter() - started) * 1000
        times.append(elapsed)
        sources = ",".join(response.meta.get("sources_used", []))
        print(f"  run {i + 1:2}: {elapsed:6.0f}ms  {len(response.results):2}条  [{sources}]  {query}")

    if not times:
        print("\n[A2] FAIL：没有任何一次成功\n")
        return False

    p50 = percentile(times, 50)
    p95 = percentile(times, 95)
    passed = p95 < SEARCH_P95_LIMIT_MS and failures == 0
    print(
        f"\n[A2] 成功 {len(times)} / 失败 {failures}  "
        f"P50={p50:.0f}ms  P95={p95:.0f}ms  阈值 P95<{SEARCH_P95_LIMIT_MS}ms  → "
        f"{'PASS' if passed else 'FAIL'}\n"
    )
    return passed


def collect_urls(limit: int) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for query in QUERIES:
        try:
            response = search(query, max_results=10, no_cache=True)
        except SearchError:
            continue
        for result in response.results:
            if result.url not in seen:
                seen.add(result.url)
                urls.append(result.url)
        if len(urls) >= limit:
            break
    return urls[:limit]


def bench_pages(count: int, urls_file: str | None = None, save_urls: str | None = None) -> bool:
    print(f"== A6 正文抓取（目标 {count} 个页面）==")
    if urls_file:
        from pathlib import Path

        lines = Path(urls_file).read_text(encoding="utf-8").splitlines()
        urls = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]
        urls = urls[:count]
        print(f"（从 {urls_file} 读取 {len(urls)} 个 URL，可复现）")
    else:
        urls = collect_urls(count)
        if save_urls and urls:
            from pathlib import Path

            Path(save_urls).write_text("\n".join(urls) + "\n", encoding="utf-8")
            print(f"（本次 URL 已保存到 {save_urls}，便于下次对比）")

    if not urls:
        print("[A6] FAIL：没有拿到可测试的 URL（搜索全部失败？）\n")
        return False

    ok = 0
    failures: list[tuple[str, str, str]] = []
    categories = {"js_required": 0, "http_error": 0, "network": 0, "extract_failed": 0, "too_short": 0}
    for i, url in enumerate(urls, 1):
        try:
            page = read_url(url, max_chars=2000, no_cache=True)
        except FetchError as exc:
            category = _classify(str(exc))
            categories[category] += 1
            failures.append((url, str(exc), category))
            print(f"  [{i:2}] FAIL  {url[:70]}  ({exc})")
            continue
        except Exception as exc:  # noqa: BLE001
            categories["network"] += 1
            failures.append((url, f"{type(exc).__name__}: {exc}", "network"))
            print(f"  [{i:2}] FAIL  {url[:70]}  ({type(exc).__name__})")
            continue

        if len(page.text) < MIN_PAGE_CHARS:
            categories["too_short"] += 1
            failures.append((url, f"正文过短 {len(page.text)} 字", "too_short"))
            print(f"  [{i:2}] FAIL  {url[:70]}  (正文仅 {len(page.text)} 字)")
            continue

        ok += 1
        print(f"  [{i:2}] OK    {len(page.text):5} 字  {url[:70]}")

    total = len(urls)
    rate = ok / total if total else 0.0
    js_required = categories["js_required"]
    fetchable = total - js_required
    fetchable_rate = ok / fetchable if fetchable else 0.0

    passed = rate >= PAGE_SUCCESS_RATE_LIMIT
    print(
        f"\n[A6] 成功 {ok}/{total}（{rate:.0%}）  阈值 ≥{PAGE_SUCCESS_RATE_LIMIT:.0%}  → "
        f"{'PASS' if passed else 'FAIL'}"
    )
    print(
        f"     分类：JS 渲染 {js_required} / HTTP 错误 {categories['http_error']} / "
        f"网络 {categories['network']} / 提取失败 {categories['extract_failed']} / "
        f"正文过短 {categories['too_short']}"
    )
    if js_required:
        print(
            f"     按「可抓取页面」计（排除 {js_required} 个必须执行 JS 的页面）："
            f"{ok}/{fetchable}（{fetchable_rate:.0%}）"
        )
    if failures:
        print("  失败明细：")
        for url, reason, category in failures:
            print(f"    - [{category}] {url}  ({reason})")
    print()
    return passed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="aggsearch 网络验收（A2 / A6）")
    parser.add_argument("--search-runs", type=int, default=20, help="A2 的搜索次数")
    parser.add_argument("--pages", type=int, default=20, help="A6 的页面数量")
    parser.add_argument("--skip-search", action="store_true", help="跳过 A2")
    parser.add_argument("--skip-pages", action="store_true", help="跳过 A6")
    parser.add_argument("--urls", help="从文件读取待测 URL（每行一个，# 开头为注释），用于可复现验收")
    parser.add_argument("--save-urls", help="把本次采集到的 URL 写入文件")
    args = parser.parse_args(argv)

    results: list[bool] = []
    if not args.skip_search:
        results.append(bench_search(args.search_runs))
    if not args.skip_pages:
        results.append(bench_pages(args.pages, args.urls, args.save_urls))

    if not results:
        print("没有要跑的项")
        return 0

    passed = all(results)
    print(f"===== 总计：{'全部通过' if passed else '存在失败'} =====")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
