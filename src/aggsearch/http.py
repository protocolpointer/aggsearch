"""统一 HTTP 层：UA、超时、限速、编码识别。"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from .normalize import check_fetchable
from .types import FetchError

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


class TokenBucket:
    """简单的令牌桶，用于对单个源限速。"""

    def __init__(self, rate: float = 1.0, capacity: float = 2.0) -> None:
        self.rate = max(rate, 0.01)
        self.capacity = max(capacity, 1.0)
        self._tokens = self.capacity
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                now = time.monotonic()
                self._tokens = min(
                    self.capacity, self._tokens + (now - self._last) * self.rate
                )
                self._last = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return True
                wait = (1.0 - self._tokens) / self.rate
            if time.monotonic() + wait > deadline:
                return False
            time.sleep(min(wait, 0.25))


class RateLimiter:
    """按主机名限速。"""

    def __init__(self, rate: float = 1.0, capacity: float = 2.0) -> None:
        self.rate = rate
        self.capacity = capacity
        self._buckets: dict[str, TokenBucket] = {}
        self._lock = threading.Lock()

    def acquire(self, url: str, timeout: float = 10.0) -> bool:
        host = (urlsplit(url).hostname or "").lower()
        with self._lock:
            bucket = self._buckets.get(host)
            if bucket is None:
                bucket = self._buckets[host] = TokenBucket(self.rate, self.capacity)
        return bucket.acquire(timeout=timeout)


@dataclass
class FetchResult:
    url: str          # 最终 URL（跟随重定向后）
    status: int
    text: str
    bytes_len: int
    truncated: bool = False


_client: httpx.Client | None = None
_client_lock = threading.Lock()
_limiter = RateLimiter(rate=1.0, capacity=2.0)


def set_rate(rate: float, capacity: float = 2.0) -> None:
    global _limiter
    _limiter = RateLimiter(rate=rate, capacity=capacity)


def get_client(proxy: str | None = None) -> httpx.Client:
    global _client
    with _client_lock:
        if _client is None:
            _client = httpx.Client(
                headers={
                    "User-Agent": DEFAULT_UA,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                    "Accept-Encoding": "gzip, deflate",
                },
                follow_redirects=True,
                max_redirects=5,
                timeout=httpx.Timeout(15.0, connect=8.0),
                proxy=proxy,
            )
        return _client


def close_client() -> None:
    global _client
    with _client_lock:
        if _client is not None:
            _client.close()
            _client = None


def decode_body(raw: bytes, content_type: str | None) -> str:
    """按 charset 头 / meta 标签 / 常见编码顺序解码。中文站点 GBK 很常见。"""
    encoding: str | None = None
    if content_type:
        m = re.search(r"charset=([\w\-]+)", content_type, re.I)
        if m:
            encoding = m.group(1).strip().lower()

    if not encoding:
        meta_match = re.search(rb"<meta[^>]+charset=[\"']?([\w\-]+)", raw[:4096], re.I)
        if meta_match:
            encoding = meta_match.group(1).decode("ascii", "ignore").lower()

    if encoding:
        if encoding in ("gb2312", "gbk"):
            encoding = "gb18030"
        try:
            return raw.decode(encoding, errors="replace")
        except LookupError:
            pass

    for candidate in ("utf-8", "gb18030"):
        try:
            return raw.decode(candidate)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
# 只重试连接类错误；读超时不重试，否则延迟直接翻倍
_RETRYABLE = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.ReadError,
    httpx.RemoteProtocolError,
)


def acquire_slot(url: str, timeout: float = 10.0) -> bool:
    """按主机限速。供其他模块（如中转解包）复用同一套节流策略。"""
    return _limiter.acquire(url, timeout=timeout)


def _read_body(resp, max_bytes: int) -> tuple[list[bytes], bool]:
    """读取响应体，超过 max_bytes 截断。"""
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            keep = max_bytes - (total - len(chunk))
            if keep > 0:
                chunks.append(chunk[:keep])
            return chunks, True
        chunks.append(chunk)
    return chunks, False


def fetch(
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: float = 8.0,
    max_bytes: int = 3_000_000,
    rate_limit: bool = True,
    max_redirects: int = 5,
    validate_redirects: bool = True,
    retries: int = 1,
) -> FetchResult:
    """GET 一个 URL，返回解码后的文本。

    重定向由本函数手动跟随，**每一跳都做 SSRF 校验**（validate_redirects=True）。
    自动跟随重定向会让"入口合法、302 跳到内网/云元数据地址"的攻击得手。
    """
    client = get_client()
    current = url
    current_params = params

    for _ in range(max_redirects + 1):
        if rate_limit:
            acquire_slot(current, timeout=timeout)

        outcome = None
        last_error: Exception | None = None

        for attempt in range(retries + 1):
            try:
                with client.stream(
                    "GET",
                    current,
                    params=current_params,
                    headers=headers,
                    timeout=timeout,
                    follow_redirects=False,
                ) as resp:
                    status = resp.status_code
                    location = resp.headers.get("location")

                    if status in REDIRECT_STATUSES and location:
                        outcome = ("redirect", urljoin(str(resp.url), location))
                        break

                    chunks, truncated = _read_body(resp, max_bytes)
                    content_type = resp.headers.get("content-type")
                    outcome = (
                        "done",
                        FetchResult(
                            url=str(resp.url),
                            status=status,
                            text=decode_body(b"".join(chunks), content_type),
                            bytes_len=sum(len(chunk) for chunk in chunks),
                            truncated=truncated,
                        ),
                    )
                    break
            except _RETRYABLE as exc:
                last_error = exc
                if attempt >= retries:
                    raise FetchError(f"网络错误：{type(exc).__name__}") from exc
                time.sleep(0.3 * (attempt + 1))

        if outcome is None:
            name = type(last_error).__name__ if last_error else "UnknownError"
            raise FetchError(f"网络错误：{name}")

        kind, payload = outcome
        if kind == "redirect":
            if validate_redirects:
                ok, reason = check_fetchable(payload)
                if not ok:
                    raise FetchError(f"重定向到不允许的地址：{reason}（目标 {payload}）")
            current = payload
            current_params = None  # 参数只对原始 URL 有意义
            continue

        return payload

    raise FetchError(f"重定向次数超过 {max_redirects} 次")
