# -*- coding: utf-8 -*-
"""应用版本号 —— 单一来源。

页面页脚、/api/health、报告封面都从这里取，避免多处手改不一致。
改版本时只动本文件 + CHANGELOG。
"""

APP_NAME = "评级材料自动审核"
__version__ = "1.3.0"
BUILD_DATE = "2026-12-02"


def version_line() -> str:
    """给界面/报告用的一行版本串。"""
    return f"v{__version__}（{BUILD_DATE}）"
