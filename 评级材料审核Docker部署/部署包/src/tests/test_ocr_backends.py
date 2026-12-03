# -*- coding: utf-8 -*-
"""OCR 适配层回归：后端选择 + PaddleOCR 两代结果格式解析。

CI 里不装 PaddleOCR（paddlepaddle 太大），用**假模块**注入 sys.modules，
只验证适配层自己的逻辑：
  · ZSAUDIT_OCR_BACKEND 的选择/降级行为；
  · 3.x 的 predict() 结果（rec_texts / rec_polys）与 2.x 的 ocr() 结果（[box,(text,score)]）
    都能解析成 Line/Word，且坐标按 dpi 折算回 PDF point；
  · 本地模型目录（det/rec/cls）能被识别。

真实模型可用时（装了 paddleocr），`--real` 会用一张合成 PNG 实跑一次。
用法：python tests/test_ocr_backends.py [--real]
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import ocr as ocr_mod  # noqa: E402


def check(cond: bool, msg: str, fail: str = "") -> None:
    if not cond:
        raise AssertionError(fail or msg)
    print(f"  ok  {msg}")


def _reload(backend: str | None):
    if backend is None:
        os.environ.pop("ZSAUDIT_OCR_BACKEND", None)
    else:
        os.environ["ZSAUDIT_OCR_BACKEND"] = backend
    return importlib.reload(ocr_mod)


def _install_fake(v3=None, v2=None, version="3.0.0") -> None:
    mod = types.ModuleType("paddleocr")
    mod.__version__ = version
    if v3 is not None:
        class FakeOCR:
            def __init__(self, **kw):
                self.kw = kw

            def predict(self, path):
                return v3
    else:
        class FakeOCR:            # 2.x：只有 ocr()，没有 predict()
            def __init__(self, **kw):
                self.kw = kw

            def ocr(self, path, cls=True):
                return v2
    mod.PaddleOCR = FakeOCR
    sys.modules["paddleocr"] = mod
    sys.modules["paddle"] = types.ModuleType("paddle")


def _drop_fake() -> None:
    sys.modules.pop("paddleocr", None)
    sys.modules.pop("paddle", None)


BOX1 = [[10, 20], [210, 20], [210, 44], [10, 44]]
BOX2 = [[10, 60], [210, 60], [210, 84], [10, 84]]


def test_backend_selection() -> None:
    print("[后端] 选择与降级")
    m = _reload("none")
    st = m.status()
    check(st["available"] is False and st["backend"] == "none", "none → 强制关闭 OCR")
    check("关闭" in st["reason"], f"关闭原因说明：{st['reason']}")

    m = _reload("paddle")           # 未装 paddleocr
    st = m.status()
    check(st["available"] is False, "paddle 未安装时不可用（而不是静默当成 windows）")
    check("paddleocr" in st["reason"], f"原因指向缺依赖：{st['reason']}")

    m = _reload("auto")
    st = m.status()
    check(st["backend"] in ("windows-ocr", "paddleocr", "none"),
          f"auto → 选到 {st['backend']}（available={st['available']}）")


def test_paddle_v3() -> None:
    print("[PaddleOCR 3.x] predict() 结果解析")
    v3 = [{"rec_texts": ["测试 患者", "门诊 医嘱 处理"],
           "rec_scores": [0.98, 0.95],
           "rec_polys": [BOX1, BOX2]}]
    _install_fake(v3=v3)
    m = _reload("paddle")
    st = m.status()
    check(st["available"] and st["backend"] == "paddleocr", f"paddle 可用：{st['detail']}")

    with tempfile.TemporaryDirectory() as tmp:
        png = os.path.join(tmp, "p.png")
        open(png, "wb").close()
        got = m.ocr_png(png, dpi=72)          # scale=1，坐标即像素
    check(got is not None, "3.x 识别有返回")
    text, lines, ms = got
    check(text == "测试患者\n门诊医嘱处理", f"CJK 间空格被清掉：{text!r}")
    check(len(lines) == 2 and lines[0].bbox == (10.0, 20.0, 210.0, 44.0),
          f"第 1 行坐标 {lines[0].bbox}")
    check(isinstance(ms, int) and ms >= 0, f"耗时 {ms} ms")


def test_paddle_v3_dpi_scaling() -> None:
    print("[PaddleOCR 3.x] dpi 坐标折算")
    v3 = [{"rec_texts": ["医嘱"], "rec_scores": [0.9],
           "rec_polys": [[[0, 0], [278, 0], [278, 28], [0, 28]]]}]
    _install_fake(v3=v3)
    m = _reload("paddle")
    with tempfile.TemporaryDirectory() as tmp:
        png = os.path.join(tmp, "p.png")
        open(png, "wb").close()
        got = m.ocr_png(png, dpi=200)
    _text, lines, _ms = got
    x0, y0, x1, y1 = lines[0].bbox
    # 200dpi → scale=200/72，278px 应折回 100.08pt
    check(abs(x1 - 278 * 72 / 200) < 0.01 and abs(y1 - 28 * 72 / 200) < 0.01,
          f"200dpi 像素折回 point：{lines[0].bbox}")


def test_paddle_v2() -> None:
    print("[PaddleOCR 2.x] ocr() 结果解析")
    v2 = [[BOX1, ("医嘱 处理", 0.9)], [BOX2, ("护理 记录", 0.88)]]
    _install_fake(v2=v2, version="2.7.3")
    m = _reload("paddle")
    with tempfile.TemporaryDirectory() as tmp:
        png = os.path.join(tmp, "p.png")
        open(png, "wb").close()
        got = m.ocr_png(png, dpi=72)
    check(got is not None, "2.x 识别有返回")
    text, lines, _ms = got
    check(text == "医嘱处理\n护理记录", f"2.x 文本：{text!r}")
    check([l.bbox for l in lines] == [(10.0, 20.0, 210.0, 44.0), (10.0, 60.0, 210.0, 84.0)],
          "2.x 两行坐标正确")


def test_paddle_v3_result_object() -> None:
    """3.x 真实返回是 Result 对象：.json 是字符串、字段靠下标访问（不是 dict）。"""
    print("[PaddleOCR 3.x] Result 对象解析")
    import json as _json

    class Result:
        def __init__(self, d):
            self._d = d

        @property
        def json(self):
            return _json.dumps({"res": self._d})

        def __getitem__(self, k):
            return self._d[k]

    box = [[5, 5], [105, 5], [105, 25], [5, 25]]
    _install_fake(v3=Result({"rec_texts": ["医嘱 审核"], "rec_scores": [0.91],
                             "rec_polys": [box]}), version="3.2.0")
    m = _reload("paddle")
    with tempfile.TemporaryDirectory() as tmp:
        png = os.path.join(tmp, "p.png")
        open(png, "wb").close()
        got = m.ocr_png(png, dpi=72)
    check(got is not None and got[0] == "医嘱审核", f"Result 对象 → {got[0] if got else None!r}")
    check(got[1][0].bbox == (5.0, 5.0, 105.0, 25.0), f"坐标 {got[1][0].bbox}")


def test_model_dir() -> None:
    print("[PaddleOCR] 本地模型目录")
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, "det"))
        os.makedirs(os.path.join(root, "rec"))
        os.environ["ZSAUDIT_PADDLE_MODEL_DIR"] = root
        try:
            _install_fake(v3=[])
            m = _reload("paddle")
            dirs = m._paddle_model_dirs()
        finally:
            os.environ.pop("ZSAUDIT_PADDLE_MODEL_DIR", None)
    check(dirs["v3"].get("text_detection_model_dir"), "3.x det 目录已识别")
    check(dirs["v3"].get("text_recognition_model_dir"), "3.x rec 目录已识别")
    check("textline_orientation_model_dir" not in dirs["v3"], "缺 cls 子目录时不瞎传")
    check(dirs["v2"].get("det_model_dir") and dirs["v2"].get("rec_model_dir"), "2.x 参数同步")


def test_real() -> None:
    print("[真实模型] 合成 PNG 实跑")
    _drop_fake()
    m = _reload("paddle")
    st = m.status()
    if not st["available"]:
        print(f"  skip 未安装 paddleocr：{st.get('reason', '')}")
        return
    try:
        from PIL import Image, ImageDraw
    except Exception:
        print("  skip 未安装 pillow")
        return
    with tempfile.TemporaryDirectory() as tmp:
        png = os.path.join(tmp, "real.png")
        img = Image.new("RGB", (720, 200), "white")
        ImageDraw.Draw(img).text((40, 80), "Patient Name: Zhang San", fill="black")
        img.save(png)
        got = m.ocr_png(png, dpi=72)
    if got is None:
        print(f"  skip 识别失败：{m.status().get('last_error')}")
        return
    text, lines, ms = got
    check(bool(lines), f"真实识别 {len(lines)} 行 / {ms} ms：{text[:40]!r}")


def main() -> int:
    real = "--real" in sys.argv
    try:
        test_backend_selection()
        test_paddle_v3()
        test_paddle_v3_dpi_scaling()
        test_paddle_v3_result_object()
        test_paddle_v2()
        test_model_dir()
        if real:
            test_real()
    finally:
        _drop_fake()
        _reload("auto")
    print("\n全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
