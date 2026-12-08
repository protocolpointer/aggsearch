"""Provider 协议、注册表、熔断状态与 HTML 解析小工具。"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from urllib.parse import urljoin

import lxml.html

from ..types import ProviderBlocked, SearchResult

REGISTRY: dict[str, type["Provider"]] = {}
_STATE: dict[str, dict[str, float]] = {}
# 失败负缓存：源刚失败过就先别再打它，避免每次都等满超时
_NEG: dict[str, tuple[float, str]] = {}

FAIL_THRESHOLD = 3
COOLDOWN_SECONDS = 300.0

# 反爬页特征词
_BLOCK_MARKERS = (
    "antispider",
    "unusual traffic",
    "验证码",
    "captcha",
    "安全验证",
    "访问过于频繁",
    "请完成验证",
    "verify you are human",
)
# 正常搜索结果页通常远大于该阈值；小页面 + 特征词基本可判定为拦截页
_BLOCK_PAGE_MAX_BYTES = 40_000


def detect_block(html: str) -> str | None:
    """检测反爬拦截页，返回命中的特征词。"""
    if not html:
        return None
    if len(html) > _BLOCK_PAGE_MAX_BYTES:
        return None
    low = html.lower()
    for marker in _BLOCK_MARKERS:
        if marker.lower() in low:
            return marker
    return None


def ensure_not_blocked(html: str, source: str) -> None:
    marker = detect_block(html)
    if marker:
        raise ProviderBlocked(f"{source} 返回反爬拦截页（命中 {marker!r}），稍后重试")


class Provider(ABC):
    """一个搜索源。"""

    name: str = ""
    weight: float = 1.0

    @abstractmethod
    def search(
        self,
        query: str,
        *,
        max_results: int = 10,
        recency: str = "any",
        lang: str = "zh-CN",
        timeout: float = 6.0,
    ) -> list[SearchResult]: ...

    def available(self) -> bool:
        """该源当前是否可用（例如需要外部服务地址）。"""
        return True


def register(cls: type[Provider]) -> type[Provider]:
    instance = cls()
    if not instance.name:
        raise ValueError(f"{cls.__name__} 缺少 name")
    REGISTRY[instance.name] = cls
    return cls


def make(name: str) -> Provider:
    if name not in REGISTRY:
        raise KeyError(f"未知搜索源：{name}，可用：{sorted(REGISTRY)}")
    return REGISTRY[name]()


def available_names() -> list[str]:
    out = []
    for name, cls in sorted(REGISTRY.items()):
        try:
            if cls().available():
                out.append(name)
        except Exception:  # noqa: BLE001 - 构造函数不应影响其他源
            continue
    return out


# --- 熔断 ---

def is_open(name: str) -> bool:
    state = _STATE.get(name)
    if not state:
        return False
    return state.get("open_until", 0.0) > time.time()


def record_success(name: str) -> None:
    _STATE[name] = {"fails": 0.0, "open_until": 0.0}


def record_failure(name: str) -> None:
    state = _STATE.setdefault(name, {"fails": 0.0, "open_until": 0.0})
    state["fails"] = state.get("fails", 0.0) + 1
    if state["fails"] >= FAIL_THRESHOLD:
        state["open_until"] = time.time() + COOLDOWN_SECONDS
        state["fails"] = 0.0


def health() -> dict[str, dict]:
    now = time.time()
    out = {}
    for name, state in _STATE.items():
        out[name] = {
            "open": state.get("open_until", 0.0) > now,
            "retry_in": round(max(0.0, state.get("open_until", 0.0) - now), 1),
        }
    return out


def reset_health() -> None:
    _STATE.clear()
    _NEG.clear()


def negative_skip(name: str, ttl: float) -> str | None:
    """该源是否在负缓存期内；返回原因或 None。"""
    entry = _NEG.get(name)
    if entry is None:
        return None
    expires, reason = entry
    if expires <= time.time():
        _NEG.pop(name, None)
        return None
    return reason


def negative_record(name: str, reason: str, ttl: float) -> None:
    if ttl <= 0:
        return
    _NEG[name] = (time.time() + ttl, reason)


def negative_clear(name: str) -> None:
    _NEG.pop(name, None)


def export_state() -> dict[str, dict[str, float]]:
    """导出熔断状态，供跨进程持久化。"""
    return {name: dict(state) for name, state in _STATE.items()}


def import_state(state: dict[str, dict[str, float]] | None) -> None:
    """合并外部状态，取更严格的一份（失败次数与冷却时间都取大）。"""
    for name, data in (state or {}).items():
        current = _STATE.setdefault(name, {"fails": 0.0, "open_until": 0.0})
        current["fails"] = max(
            float(current.get("fails", 0.0)), float(data.get("fails", 0.0))
        )
        current["open_until"] = max(
            float(current.get("open_until", 0.0)), float(data.get("open_until", 0.0))
        )


# --- HTML 工具 ---

def text_of(el) -> str:
    if el is None:
        return ""
    try:
        return " ".join(el.text_content().split())
    except Exception:  # noqa: BLE001
        return ""


def first(el, css: str):
    if el is None:
        return None
    try:
        found = el.cssselect(css)
    except Exception:  # noqa: BLE001 - cssselect 语法异常时退化为空
        return None
    return found[0] if found else None


def parse_html(html: str):
    try:
        return lxml.html.fromstring(html)
    except Exception:  # noqa: BLE001 - 解析失败由调用方处理
        return None


def absolutize(base: str, url: str) -> str:
    if not url:
        return ""
    url = url.strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return urljoin(base, url)
