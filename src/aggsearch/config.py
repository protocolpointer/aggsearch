"""配置加载：默认值 + 可选 TOML + 环境变量覆盖。"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_WEIGHTS = {"bing": 1.0, "sogou": 1.0, "so360": 0.9, "searxng": 1.0}
DEFAULT_SOURCES = ["bing", "sogou", "so360"]


def default_cache_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
        return base / "aggsearch" / "cache.db"
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "aggsearch" / "cache.db"


@dataclass
class Config:
    sources: list[str] = field(default_factory=lambda: list(DEFAULT_SOURCES))
    weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    timeout: float = 6.0
    max_results: int = 10
    rrf_k: int = 60
    max_per_source_ratio: float = 0.7
    # 默认开启重排：实测对"中文疑问式查询"能明显纠正泛化结果
    rerank_default: bool = True
    # 单个源失败后的冷却时间（秒）：期间直接跳过，不再等超时
    negative_ttl: int = 60
    # 单次 search 的总时限（秒），覆盖所有源 + 中转解包
    search_deadline: float = 12.0
    max_chars: int = 8000
    max_page_bytes: int = 5_000_000
    cache_path: Path = field(default_factory=default_cache_dir)
    query_ttl: int = 3600
    page_ttl: int = 604800
    cache_enabled: bool = True
    per_host_rps: float = 1.0
    proxy: str | None = None
    searxng_url: str | None = None
    extract_min_chars: int = 80


def _candidates() -> list[Path]:
    out: list[Path] = []
    env = os.environ.get("AGGSEARCH_CONFIG")
    if env:
        out.append(Path(env))
    out.append(Path.cwd() / "config.toml")
    if os.name != "nt":
        out.append(Path.home() / ".config" / "aggsearch" / "config.toml")
    else:
        out.append(Path(os.environ.get("APPDATA", Path.home())) / "aggsearch" / "config.toml")
    return out


def load_config(path: str | Path | None = None) -> Config:
    cfg = Config()
    target: Path | None = None
    if path:
        target = Path(path)
    else:
        for candidate in _candidates():
            if candidate.is_file():
                target = candidate
                break

    if target and target.is_file():
        with target.open("rb") as fh:
            data = tomllib.load(fh)
        _apply(cfg, data)

    # 环境变量优先
    if os.environ.get("AGGSEARCH_SEARXNG_URL"):
        cfg.searxng_url = os.environ["AGGSEARCH_SEARXNG_URL"]
    if os.environ.get("AGGSEARCH_NO_CACHE") in ("1", "true", "yes"):
        cfg.cache_enabled = False
    if os.environ.get("AGGSEARCH_CACHE"):
        cfg.cache_path = Path(os.environ["AGGSEARCH_CACHE"])

    return cfg


def _apply(cfg: Config, data: dict) -> None:
    search = data.get("search", {})
    if "sources" in search:
        cfg.sources = list(search["sources"])
    if "timeout" in search:
        cfg.timeout = float(search["timeout"])
    if "max_results" in search:
        cfg.max_results = int(search["max_results"])
    if "rrf_k" in search:
        cfg.rrf_k = int(search["rrf_k"])
    if "max_per_source_ratio" in search:
        cfg.max_per_source_ratio = float(search["max_per_source_ratio"])
    if "rerank" in search:
        cfg.rerank_default = bool(search["rerank"])
    if "negative_ttl" in search:
        cfg.negative_ttl = int(search["negative_ttl"])
    if "deadline" in search:
        cfg.search_deadline = float(search["deadline"])
    if "per_host_rps" in search:
        cfg.per_host_rps = float(search["per_host_rps"])

    weights = data.get("weights", {})
    if weights:
        cfg.weights.update({k: float(v) for k, v in weights.items()})

    cache = data.get("cache", {})
    if "enabled" in cache:
        cfg.cache_enabled = bool(cache["enabled"])
    if "path" in cache:
        cfg.cache_path = Path(cache["path"])
    if "query_ttl" in cache:
        cfg.query_ttl = int(cache["query_ttl"])
    if "page_ttl" in cache:
        cfg.page_ttl = int(cache["page_ttl"])

    extract = data.get("extract", {})
    if "max_chars" in extract:
        cfg.max_chars = int(extract["max_chars"])
    if "min_chars" in extract:
        cfg.extract_min_chars = int(extract["min_chars"])

    net = data.get("network", {})
    if "proxy" in net:
        cfg.proxy = net["proxy"] or None
    if "searxng_url" in net:
        cfg.searxng_url = net["searxng_url"] or None
