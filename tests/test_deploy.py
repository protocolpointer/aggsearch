"""部署产物的静态校验。

本机没有 Docker，无法实机验证 compose 能否启动；
这里保证文件可解析、关键字段齐全，实机验证见 deploy/README.md 第 4 节。
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"


def load(relative: str) -> dict:
    return yaml.safe_load((DEPLOY / relative).read_text(encoding="utf-8"))


def test_compose_defines_searxng_service():
    service = load("docker-compose.yml")["services"]["searxng"]
    assert service["image"].startswith("searxng/searxng:")
    assert service["restart"] == "unless-stopped"
    assert "./searxng:/etc/searxng:rw" in service["volumes"]


def test_compose_binds_localhost_by_default():
    service = load("docker-compose.yml")["services"]["searxng"]
    assert service["ports"][0].startswith("127.0.0.1:"), "默认不应对公网暴露"


def test_compose_hardens_container():
    service = load("docker-compose.yml")["services"]["searxng"]
    assert "ALL" in service["cap_drop"]
    assert service["healthcheck"]["test"]


def test_settings_enables_json_output():
    settings = load("searxng/settings.yml")
    assert "json" in settings["search"]["formats"], "aggsearch 依赖 json 格式"


def test_settings_secret_key_is_placeholder():
    settings = load("searxng/settings.yml")
    assert settings["server"]["secret_key"].startswith("CHANGE_ME"), (
        "仓库里不能放真实密钥，部署时用 openssl rand -hex 32 替换"
    )


def test_settings_extends_defaults():
    settings = load("searxng/settings.yml")
    assert settings["use_default_settings"] is True
    assert settings["server"]["limiter"] is False
    assert settings["server"]["port"] == 8080


def test_deploy_readme_covers_checkpoints():
    text = (DEPLOY / "README.md").read_text(encoding="utf-8")
    for keyword in ("format=json", "check_searxng.py", "AGGSEARCH_SEARXNG_URL", "未在本机实机运行"):
        assert keyword in text, f"部署文档缺少关键内容：{keyword}"
