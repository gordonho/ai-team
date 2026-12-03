# -*- coding: utf-8 -*-
"""资源与数据目录定位 —— 同时支持源码运行和 PyInstaller 单文件 exe。

源码运行时：
    BASE    = 仓库根（app.py 所在目录）
    data/   = 仓库根下 data/

PyInstaller 单文件运行（Windows exe）时：
    资源（static/、rules/）在解包目录 sys._MEIPASS 下，随 exe 一起分发；
    data/（上传材料、任务结果、缓存）**不能**放在解包目录——每次退出都会被删，
    所以放到 exe 同级的 data/ 下，用户能看见、能清理。

所有模块统一从这里取路径，避免各自算 BASE 在打包后错位。
"""
from __future__ import annotations

import os
import sys


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打包出的 exe 里。"""
    return bool(getattr(sys, "frozen", False))


def _resource_base() -> str:
    if is_frozen():
        # onefile 解包目录；onedir 则是 exe 同级
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _writable_base() -> str:
    """可写目录：exe 所在目录（或源码根）。"""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


#: 只读资源根（static/、rules/、samples/）
BASE = _resource_base()
#: 可写根（data/）
WROOT = _writable_base()
DATA = os.path.join(WROOT, "data")


def resource(*parts: str) -> str:
    return os.path.join(BASE, *parts)


def writable(*parts: str) -> str:
    p = os.path.join(DATA, *parts)
    os.makedirs(p, exist_ok=True)
    return p
