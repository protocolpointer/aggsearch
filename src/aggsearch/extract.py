"""正文抓取与清洗：trafilatura 为主，lxml 兜底。"""

from __future__ import annotations

import hashlib
import re

import lxml.html
import trafilatura

from .cache import Cache
from .config import Config, load_config
from .http import fetch
from .normalize import canonical_url, check_fetchable
from .types import FetchError, Page

_WS = re.compile(r"[ \t\u3000]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_BAD_BYLINE = ("昵称", "邮箱", "引用地址", "版权所有", "登录", "注册")


def _clean_byline(value: str | None) -> str | None:
    """作者字段常抓到模板文字，做一次合理性检查。"""
    if not value:
        return None
    text = " ".join(value.split())
    if not text or len(text) > 40:
        return None
    if any(bad in text for bad in _BAD_BYLINE):
        return None
    # 形如 "昵称 昵称" 的重复占位
    words = text.split()
    if len(words) >= 2 and len(set(words)) <= len(words) // 2:
        return None
    return text


def _page_key(url: str) -> str:
    return "page:" + hashlib.sha1(canonical_url(url).encode("utf-8")).hexdigest()


def _truncate(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    cut = text[:max_chars]
    # 尽量在段落边界截断
    pos = max(cut.rfind("\n\n"), cut.rfind("。"), cut.rfind(". "))
    if pos > max_chars * 0.6:
        cut = cut[: pos + 1]
    return cut.rstrip() + "\n\n…（已截断）", True


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _WS.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n\n", text).strip()


def _fallback_extract(html: str) -> str:
    """trafilatura 失败时的兜底：去脚本样式后取正文文本。"""
    try:
        doc = lxml.html.fromstring(html)
    except Exception:  # noqa: BLE001
        return ""
    for bad in doc.xpath("//script | //style | //noscript | //nav | //footer | //header"):
        bad.getparent().remove(bad)
    body = doc.find("body")
    target = body if body is not None else doc
    return _clean(target.text_content())


def read_url(
    url: str,
    *,
    max_chars: int | None = None,
    no_cache: bool = False,
    config: Config | None = None,
) -> Page:
    """抓取一个 URL 并返回 markdown 正文。"""
    cfg = config or load_config()
    limit = max_chars if max_chars is not None else cfg.max_chars

    ok, reason = check_fetchable(url)
    if not ok:
        raise FetchError(f"拒绝抓取：{reason}")

    cache = Cache(
        cfg.cache_path,
        query_ttl=cfg.query_ttl,
        page_ttl=cfg.page_ttl,
        enabled=cfg.cache_enabled and not no_cache,
    )
    key = _page_key(url)
    try:
        cached = cache.get_json(key)
        if cached:
            page = Page(
                url=cached["url"],
                final_url=cached.get("final_url", cached["url"]),
                title=cached.get("title", ""),
                text=cached.get("text", ""),
                byline=cached.get("byline"),
                published=cached.get("published"),
                truncated=cached.get("truncated", False),
                from_cache=True,
            )
            return page

        res = fetch(
            url,
            timeout=12.0,
            max_bytes=cfg.max_page_bytes,
            headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
        )
        if res.status >= 400:
            raise FetchError(f"HTTP {res.status}")
        if not res.text.strip():
            raise FetchError("页面内容为空")

        html = res.text
        text = ""
        title = ""
        byline = None
        published = None

        try:
            meta = trafilatura.extract_metadata(html)
            if meta is not None:
                title = (meta.title or "").strip()
                byline = _clean_byline(meta.author)
                published = (meta.date or "").strip() or None
        except Exception:  # noqa: BLE001 - 元数据失败不影响正文
            pass

        try:
            text = trafilatura.extract(
                html,
                output_format="markdown",
                include_links=False,
                include_comments=False,
                include_tables=True,
                favor_recall=True,
            ) or ""
        except Exception:  # noqa: BLE001
            text = ""

        if len(_clean(text)) < cfg.extract_min_chars:
            fallback = _fallback_extract(html)
            if len(fallback) > len(_clean(text)):
                text = fallback
                if not title:
                    doc = lxml.html.fromstring(html)
                    node = doc.find(".//title")
                    if node is not None and node.text:
                        title = node.text.strip()

        text = _clean(text)
        if not text:
            raise FetchError("无法从页面提取正文")

        text, truncated = _truncate(text, limit)
        page = Page(
            url=url,
            final_url=res.url,
            title=title or res.url,
            text=text,
            byline=byline,
            published=published,
            truncated=truncated,
        )

        cache.set_json(
            key,
            {
                "url": page.url,
                "final_url": page.final_url,
                "title": page.title,
                "text": page.text,
                "byline": page.byline,
                "published": page.published,
                "truncated": page.truncated,
            },
            cfg.page_ttl,
        )
        return page
    finally:
        cache.close()
