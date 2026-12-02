"""URL 归一化、去重键、抓取前安全校验。"""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# 追踪/会话参数，归一化时丢弃，避免同一页面被当成多条
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "utm_name", "utm_reader", "utm_referrer",
    "spm", "scm", "from", "from_source", "source", "src",
    "share_token", "share_source", "share_medium", "share_plat", "share_session_id",
    "ref", "refer", "referer", "referrer",
    "fbclid", "gclid", "msclkid", "yclid", "igshid", "mc_cid", "mc_eid",
    "_hsenc", "_hsmi", "hmsr", "hmpl", "hmcu", "hmkw", "hmci",
    "sa", "ved", "usg", "sxsrf", "ei", "uact", "sourceid", "gs_lcp", "oq", "esrc",
    "wfr", "forbes_referrer", "xtor", "cmpid", "ncid", "sr_share",
}

_DEFAULT_PORTS = {"http": 80, "https": 443}
_TITLE_NOISE = re.compile(r"[\s\-–—_|:：,，.。!！?？/\\()（）\[\]【】\"'“”‘’]+")


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def canonical_url(url: str) -> str:
    """标准化 URL：用于跨源去重。

    小写 scheme/host、去默认端口、去 fragment、去追踪参数、去尾斜杠、
    剩余 query 排序，保证同一页面在不同源下得到同一个键。
    """
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        url = "https:" + url
    try:
        parts = urlsplit(url)
    except ValueError:
        return url

    scheme = (parts.scheme or "https").lower()
    if scheme not in ("http", "https"):
        return url

    host = (parts.hostname or "").lower()
    if not host:
        return url

    try:
        port = parts.port
    except ValueError:
        port = None

    netloc = host
    if port and port != _DEFAULT_PORTS.get(scheme):
        netloc = f"{host}:{port}"

    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/") or "/"

    pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")
    ]
    pairs.sort()
    query = urlencode(pairs)

    return urlunsplit((scheme, netloc, path, query, ""))


def title_key(title: str) -> str:
    """标题归一化，用于同源标题去重。"""
    return _TITLE_NOISE.sub("", (title or "").lower())


def _blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def check_fetchable(url: str) -> tuple[bool, str]:
    """抓取前的 SSRF 校验。

    返回 (ok, reason)。只允许 http/https，且解析后的所有地址都必须是公网地址。
    注意：这里做的是 DNS 解析后的地址校验，仍存在 DNS rebinding 的理论窗口，
    对当前用途（公开网页抓取）足够。
    """
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False, "URL 无法解析"

    if parts.scheme not in ("http", "https"):
        return False, f"不支持的协议：{parts.scheme or '(空)'}"

    host = parts.hostname
    if not host:
        return False, "缺少主机名"

    try:
        port = parts.port or _DEFAULT_PORTS[parts.scheme]
    except ValueError:
        return False, "端口非法"

    # 直接写 IP 的情况
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        if _blocked_ip(literal):
            return False, f"目标为内网/保留地址：{host}"
        return True, ""

    if host.lower() in {"localhost", "localhost.localdomain"}:
        return False, "目标为本地主机"

    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        return False, f"域名解析失败：{exc}"

    if not infos:
        return False, "域名无解析结果"

    for info in infos:
        addr = str(info[4][0]).split("%")[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if _blocked_ip(ip):
            return False, f"域名解析到内网/保留地址：{addr}"

    return True, ""
