# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包规格：评级材料自动审核 单文件 exe。

用法（在 Windows 上，已装好 requirements）：
    pip install pyinstaller
    pyinstaller --clean --noconfirm ratingdoc-audit.spec

产物：dist/评级材料审核.exe（单文件，双击即用）

要点
----
- rules/、static/、samples/ 随 exe 一起打包（只读资源）。
- data/ 不打进去：运行时在 exe 同级自动创建，用户能看到审核结果。
- Windows 系统 OCR（winrt-*）用 hiddenimports 显式列出，
  否则 PyInstaller 的静态分析会漏掉这些按需导入的模块。
- console=True：留一个黑窗口显示运行日志并作为"关闭即停服务"的开关，
  对医疗现场的非技术用户反而比静默托盘更可控。
"""
import os
import sys

SRC = os.path.abspath(".")

datas = [
    (os.path.join(SRC, "rules"), "rules"),
    (os.path.join(SRC, "static"), "static"),
    (os.path.join(SRC, "samples"), "samples"),
]

# 页面/规则里可能被动态引用的模块，显式列出来
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "winrt.windows.media.ocr",
    "winrt.windows.graphics.imaging",
    "winrt.windows.storage",
    "winrt.windows.storage.streams",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.globalization",
]

excludes = [
    # 单文件不装 PaddleOCR/ONNX，Windows 用系统 OCR；装了也没用只会撑大体积
    "paddle",
    "paddleocr",
    "paddlex",
    "onnxruntime",
    "matplotlib",
    "pandas",
    "scipy",
    "tkinter",
    "PyQt5",
    "PySide6",
]

a = Analysis(
    [os.path.join(SRC, "launcher.py")],
    pathex=[SRC],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="评级材料审核",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(SRC, "static", "app.ico") if os.path.exists(
        os.path.join(SRC, "static", "app.ico")) else None,
)
