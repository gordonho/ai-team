# -*- coding: utf-8 -*-
"""截图 OCR 的两条回归：一页多图要全识，识别不足才放大重试。

背景（实测某院基础项）：
  · 一页拼 3 张 486×1080 手机截图，旧逻辑只识最大那一张 → 另外两张的
    日期、单号、病案号全丢；改后 3 张全识，字符量 136 → 572；
  · 810×1080 的图 1x 只出 7 行 74 字，2x 出 15 行 122 字；而 1920×1080
    的图 1x 已有 79 行，放大只多 6 行、耗时翻倍 → 必须按结果决定是否放大。
"""
from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PIL import Image
import pymupdf

from core import pdfdoc
from core.models import Line, Word


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print(f"  ok  {msg}")


def fake_ocr(n_lines: int):
    """假 OCR：返回固定条数的行，记录每次送入的图宽，便于断言是否被放大。"""
    calls: list[int] = []

    def _fake(path, dpi: int = 72):
        w = Image.open(path).width
        calls.append(w)
        # 真实引擎放大后能多认出一些字（细节变清楚），这里按图宽模拟：每 400px 多 1 字
        tail = "字" * (w // 400)
        lines = [Line(f"第{i}行界面文字{tail}", 0, i * 30, w * 0.6, i * 30 + 20,
                      [Word(f"第{i}行界面文字{tail}", 0, i * 30, w * 0.6, i * 30 + 20)])
                 for i in range(n_lines)]
        return "".join(l.text for l in lines), lines, 3

    return _fake, calls


def make_pix(path: str, w: int, h: int):
    Image.new("RGB", (w, h), "white").save(path)
    return pymupdf.Pixmap(path)


def with_env(val: str | None):
    old = os.environ.get("ZSAUDIT_OCR_UPSCALE")
    if val is None:
        os.environ.pop("ZSAUDIT_OCR_UPSCALE", None)
    else:
        os.environ["ZSAUDIT_OCR_UPSCALE"] = val
    return old


def restore(old):
    if old is None:
        os.environ.pop("ZSAUDIT_OCR_UPSCALE", None)
    else:
        os.environ["ZSAUDIT_OCR_UPSCALE"] = old


def main() -> None:
    origin = pdfdoc.ocr_mod.ocr_png
    tmp = tempfile.mkdtemp()
    try:
        print("[自适应] 1x 识别够用（20 行）→ 不放大，只调一次")
        with_env(None)
        fake, calls = fake_ocr(20)
        pdfdoc.ocr_mod.ocr_png = fake
        pix = make_pix(os.path.join(tmp, "a.png"), 1200, 800)
        got = pdfdoc._ocr_image_adaptive(pix, (0, 0, 300, 200), os.path.join(tmp, "o1.png"))
        check(len(calls) == 1 and calls[0] == 1200, f"应只识别一次且为原宽，实际 {calls}")
        check(got[3] == 1, f"应标记为 1x，实际 {got[3]}")

        print("[自适应] 1x 只有 2 行 → 放 2 倍重来，取字符更多的那次")
        fake, calls = fake_ocr(2)
        pdfdoc.ocr_mod.ocr_png = fake
        got = pdfdoc._ocr_image_adaptive(pix, (0, 0, 300, 200), os.path.join(tmp, "o2.png"))
        check(len(calls) == 2, f"应识别两次（1x 与 2x），实际 {len(calls)} 次")
        check(calls[1] == 2400, f"第二次应是 2 倍宽，实际 {calls[1]}")
        check(got[3] == 2, f"应标记为 2x，实际 {got[3]}")
        check(len(got[0]) == 2, f"行数应来自 2x 结果，实际 {len(got[0])}")

        print("[开关] ZSAUDIT_OCR_UPSCALE=0 → 关闭重试，只识别一次")
        with_env("0")
        fake, calls = fake_ocr(2)
        pdfdoc.ocr_mod.ocr_png = fake
        got = pdfdoc._ocr_image_adaptive(pix, (0, 0, 300, 200), os.path.join(tmp, "o3.png"))
        check(len(calls) == 1, f"关闭时不应重试，实际 {len(calls)} 次")
        check(got[3] == 1, f"应标记为 1x，实际 {got[3]}")
        restore(None)

        print("[多图] 一页 3 张截图，三张都要 OCR，坐标各自折回")
        pdf = os.path.join(tmp, "three.pdf")
        doc = pymupdf.open()
        page = doc.new_page(width=595, height=842)
        for i, x in enumerate((30, 220, 410)):
            p = os.path.join(tmp, f"img{i}.png")
            Image.new("RGB", (600, 800), "white").save(p)
            page.insert_image(pymupdf.Rect(x, 100, x + 160, 100 + 300), filename=p)
        doc.save(pdf)
        doc.close()
        fake, calls = fake_ocr(20)
        pdfdoc.ocr_mod.ocr_png = fake
        got = pdfdoc._ocr_page_image(pdf, 1, os.path.join(tmp, "pg.png"), 200)
        check(got is not None, "多图页应能识别")
        check(len(calls) == 3, f"3 张图应各识别一次，实际 {len(calls)} 次")
        check(got[2].count("x") >= 3, f"说明里应列出 3 张图的尺寸，实际「{got[2]}」")
        xs = [round(l.x0) for l in got[0]]
        check(min(xs) >= 25 and max(xs) > 400,
              f"三张图的坐标都应折回 PDF 坐标系（应横跨页面），实际 x={xs[:6]}")

        print("[降级] 页内没有可用嵌入图 → 走整页渲染，不崩")
        blank_pdf = os.path.join(tmp, "blank.pdf")
        doc = pymupdf.open()
        pg = doc.new_page(width=595, height=842)
        pg.insert_text((72, 100), "纯文字页", fontsize=14)
        doc.save(blank_pdf)
        doc.close()
        fake, calls = fake_ocr(5)
        pdfdoc.ocr_mod.ocr_png = fake
        got = pdfdoc._ocr_page_image(blank_pdf, 1, os.path.join(tmp, "b.png"), 200)
        check(got is not None and got[2] == "整页渲染",
              f"无图页应走整页渲染，实际 {got[2] if got else None}")
    finally:
        pdfdoc.ocr_mod.ocr_png = origin
        restore(None)

    print("\n全部通过：多图全识 + 按识别质量决定是否放大。")


if __name__ == "__main__":
    main()
