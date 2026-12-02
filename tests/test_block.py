"""反爬拦截页识别测试。"""

from __future__ import annotations

import pytest

from aggsearch.providers.base import detect_block, ensure_not_blocked
from aggsearch.types import ProviderBlocked


def test_detects_sogou_antispider_page():
    html = '<html><body><div class="antispider">请输入验证码</div></body></html>'
    assert detect_block(html) == "antispider"


def test_detects_captcha_small_page():
    assert detect_block("<html><body>Please complete the CAPTCHA</body></html>") == "captcha"


def test_large_page_is_never_block_page():
    """正常结果页里出现"验证码"字样不应误判（例如搜索词本身就是它）。"""
    html = "<html>" + ("x" * 50_000) + "验证码 captcha</html>"
    assert detect_block(html) is None


def test_ensure_not_blocked_raises():
    with pytest.raises(ProviderBlocked):
        ensure_not_blocked("<html><body>antispider</body></html>", "sogou")


def test_ensure_not_blocked_passes():
    ensure_not_blocked("<html>" + "正常内容" * 1000 + "</html>", "bing")
