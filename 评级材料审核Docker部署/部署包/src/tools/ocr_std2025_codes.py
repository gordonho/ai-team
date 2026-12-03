# -*- coding: utf-8 -*-
"""单独识别附表每一页的「项目代码」列（600dpi 窄条裁切）。

为什么要单独做这一遍：
- 整页 300dpi OCR 时，`01.01.8` 会被读成 `01.08.1`（数字串相同、顺序错乱），
  导致块切分全乱（实测把「病房医嘱处理」8 级拆成一个 7 级块 + 一个空名块）。
- 代码列只有 5 个字符宽，单独裁出来按 600dpi 识别后基本 100% 正确
  （p11 → 01.01.1~01.01.6，p12 → 01.01.7 / 01.01.8 / 01.02.1 / 01.02.2）。
- 同时拿到每个代码的 y 坐标，作为行锚点，比整页 OCR 的锚点更准。

输出：data/std2025_src/codes/pNN.json  [{"code":"01.01.7","y":123.4}]
"""
from __future__ import annotations

import json
import os
import re
import sys

import pymupdf
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import ocr as ocr_mod  # noqa: E402

SRC = r"C:\Users\user\Desktop\国家卫生健康委医政司关于征求智慧医疗分级评价方法及标准（2025版）意见的函(1).pdf"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "std2025_src", "codes")
WORK = os.path.join(ROOT, "data", "std2025_src", "_work")
DPI = 600
CLIP = (178, 80, 240, 595)      # 代码列
CODE_RE = re.compile(r"^\s*(\d{2})\s*[.,·•:：]\s*(\d{1,2})\s*[.,·∶•]?\s*(\d)\s*$")


def norm(t: str) -> tuple[str, int] | None:
    s = (t.replace("O", "0").replace("o", "0").replace("I", "1")
         .replace("l", "1").replace("|", "1").replace("．", ".").replace("，", "."))
    m = CODE_RE.match(s)
    if m:
        return f"{m.group(1)}.{int(m.group(2)):02d}.{m.group(3)}", 0
    dg = re.sub(r"[^0-9]", "", s)
    if len(dg) in (4, 5):
        dg = dg.ljust(5, "0")
        return f"{dg[:2]}.{dg[2:4]}.{dg[4]}", 1     # 带修复标记
    return None


def one(page_no: int) -> list[dict]:
    with pymupdf.open(SRC) as d:
        pix = d[page_no - 1].get_pixmap(dpi=DPI, clip=pymupdf.Rect(*CLIP),
                                        colorspace=pymupdf.csRGB, alpha=False)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    path = os.path.join(WORK, f"code_{page_no:02d}.jpg")
    im.save(path, quality=95)
    got = ocr_mod.ocr_png(path, dpi=DPI)
    if not got:
        return []
    out = []
    for ln in got[1]:
        r = norm(ln.text)
        if r:
            out.append({"code": r[0], "fixed": r[1],
                        "y": round(ln.y0 + CLIP[1], 1)})
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(WORK, exist_ok=True)
    force = "--force" in sys.argv
    pages = [int(x) for x in sys.argv[1:] if x.isdigit()] or list(range(11, 55))
    for no in pages:
        fp = os.path.join(OUT, f"p{no:02d}.json")
        if os.path.exists(fp) and not force:
            continue
        rows = one(no)
        with open(fp, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
        print(f"p{no:02d} {len(rows)} 个代码: "
              f"{', '.join(r['code'] for r in rows)}", flush=True)


if __name__ == "__main__":
    main()
