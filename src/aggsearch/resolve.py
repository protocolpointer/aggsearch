"""解包搜索引擎的中转链接。

三种中转形式：
1. HTTP 302（Location 头）
2. body 内 JS 跳转（搜狗 ``window.location.replace("...")``）
3. meta refresh
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from .http import RateLimiter, get_client

_WRAPPED_RULES = (
    ("sogou.com", "/link"),
    ("so.com", "/link"),
    ("bing.com", "/ck/"),
)

# 解包走独立的、更宽松但仍有上限的限速器：
# 这些是"点击跳转"类端点，每次搜索可能有 5~10 个，但也不能无限并发。
_redirect_limiter = RateLimiter(rate=4.0, capacity=4.0)

_MAX_REDIRECT_BODY = 200_000

_REDIRECT_PATTERNS = (
    re.compile(r"""window\.location\.replace\(\s*["']([^"']+)["']""", re.I),
    re.compile(r"""window\.location(?:\.href)?\s*=\s*["']([^"']+)["']""", re.I),
    re.compile(r"""location\.href\s*=\s*["']([^"']+)["']""", re.I),
    re.compile(r"""URL=['"]?(https?://[^'"\s>]+)""", re.I),
)


def is_wrapped(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    path = parts.path or ""
    if host.startswith("www."):
        host = host[4:]
    for domain, prefix in _WRAPPED_RULES:
        matched_host = host == domain or host.endswith("." + domain)
        if matched_host and (path.startswith(prefix) or prefix in path):
            return True
    return False


def extract_redirect_html(html: str) -> str | None:
    """从跳转页 HTML 里提取真实地址。"""
    if not html:
        return None
    for pattern in _REDIRECT_PATTERNS:
        match = pattern.search(html)
        if match:
            target = match.group(1).strip()
            if target.startswith(("http://", "https://")):
                return target
    return None


def resolve_one(url: str, *, timeout: float = 3.0) -> str:
    """解析一个中转链接；无法解析时原样返回。"""
    _redirect_limiter.acquire(url, timeout=timeout)
    try:
        client = get_client()
        with client.stream("GET", url, follow_redirects=False, timeout=timeout) as resp:
            location = resp.headers.get("location")
            if location and location.startswith("http"):
                return location

            content_type = (resp.headers.get("content-type") or "").lower()
            if "html" not in content_type and "text" not in content_type:
                return url

            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes():
                chunks.append(chunk)
                total += len(chunk)
                if total > _MAX_REDIRECT_BODY:
                    break
            body = b"".join(chunks).decode("utf-8", "replace")
            found = extract_redirect_html(body)
            if found:
                return found
    except Exception:  # noqa: BLE001 - 解包失败不影响主流程
        pass
    return url


def resolve_many(
    urls: list[str], *, max_workers: int = 4, timeout: float = 3.0
) -> dict[str, str]:
    """并发解包一批中转链接，返回 {原地址: 真实地址}。"""
    targets = [u for u in dict.fromkeys(urls) if is_wrapped(u)]
    if not targets:
        return {}

    mapping: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(targets))) as pool:
        futures = {pool.submit(resolve_one, u, timeout=timeout): u for u in targets}
        for future, original in futures.items():
            try:
                mapping[original] = future.result()
            except Exception:  # noqa: BLE001
                mapping[original] = original
    return mapping
