# -*- coding: utf-8 -*-
"""OCR 选型：先摸清本机有什么，再决定要不要写代码。

结论先行：能装上什么比「哪个方案更好」重要——演示机是这台 Mac mini。
"""
import shutil, subprocess, sys, platform

print("平台:", platform.platform(), platform.machine())

候 = {
    "tesseract": "tesseract --version",
    "paddleocr": f"{sys.executable} -c 'import paddleocr; print(paddleocr.__version__)'",
    "rapidocr": f"{sys.executable} -c 'import rapidocr_onnxruntime; print(rapidocr_onnxruntime.__version__)'",
    "cnocr": f"{sys.executable} -c 'import cnocr; print(cnocr.__version__)'",
    "pdftoppm": "pdftoppm -v",
    "sips": "which sips",
}
for 名, 命 in 候.items():
    try:
        r = subprocess.run(命, shell=True, capture_output=True, text=True, timeout=25)
        out = (r.stdout or r.stderr).strip().splitlines()
        首 = out[0] if out else ""
        print(f"  {'✓' if r.returncode == 0 else '✗'} {名:12s} {首[:70]}")
    except Exception as e:
        print(f"  ✗ {名:12s} {e}")

# macOS 自带 Vision 框架可以走 shortcuts 或 pyobjc，先看 pyobjc 在不在
try:
    import Vision  # noqa
    print("  ✓ pyobjc-Vision 可用（macOS 原生 OCR，中文识别质量通常最好）")
except Exception as e:
    print(f"  ✗ pyobjc-Vision {type(e).__name__}")
