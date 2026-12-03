# -*- coding: utf-8 -*-
"""截图「是否完整（非局部裁剪）」判定的回归用例（合成页面，不依赖真实 PDF）。

反例放在修复方向的对侧，防止以后又把判据改回「图占页宽不够就是裁剪」：

  不许命中（真阳性方向 = 误报）：
    · 手机竖屏截图 486×1080（宽高比 0.45，比 min_aspect 0.5 小）
    · 一页拼 3 张竖屏截图（每张只占页宽 22%）
    · 封面通栏院名横幅（宽高比 5+，是版式装饰）

  必须命中（真阴性方向 = 漏报）：
    · 只截了一行表格的条带图（宽高比 6）
    · 只截了一列/一条竖边的窄条（宽高比 0.30）
    · 图块超出纸张边界（插入时被裁掉）

实测背景：某院基础项 250 页，旧判据命中 77 页，其中 66 页是手机竖屏截图误报。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import rules
from core.models import Doc, ImageBox, Page

PAGE_W, PAGE_H = 595.0, 842.0


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print(f"  ok  {msg}")


CFG = rules.load_cfg(os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "rules", "rules.yaml"))


def run(pages: list[Page]) -> list:
    doc = Doc(name="测试材料.pdf", path="", pages=pages, page_count=len(pages))
    return rules.rule_c_fullscreen({"docs": [doc], "cfg": CFG})


def page_of(*boxes: ImageBox, index: int = 2) -> Page:
    return Page(index=index, width=PAGE_W, height=PAGE_H, images=list(boxes))


def blank(index: int = 1) -> Page:
    """封面页：C1 跳过第一页，被测页统一放在第 2 页。"""
    return Page(index=index, width=PAGE_W, height=PAGE_H)


def box(x0: float, y0: float, w: float, h: float, px_w: int = 0) -> ImageBox:
    return ImageBox(x0, y0, x0 + w, y0 + h, px_w=px_w, px_h=int(px_w * h / w) if px_w else 0)


def main() -> None:
    print("[误报] 手机竖屏截图 486×1080（比例 0.45）不得判成条带裁剪")
    portrait = box(203, 222, 188.5, 419, px_w=486)      # 9:20 手机屏比例
    fs = run([blank(), page_of(portrait)])
    check(not fs, f"手机竖屏是正常比例，不应报裁剪，实际 {[f.message for f in fs]}")

    print("[误报] 一页拼 3 张竖屏截图，每张只占页宽 22%，不得判成局部裁剪")
    three = [box(40 + i * 175, 200, 165, 366, px_w=486) for i in range(3)]
    fs = run([blank(), page_of(*three)])
    check(not fs, f"拼版页每张都是完整界面，不应报裁剪，实际 {[f.message for f in fs]}")
    check(len(rules.shot_images(page_of(*three))) == 3,
          "三张都应被识别为「截图级图块」")

    print("[误报] 封面通栏院名横幅（比例 5.7、超出页宽）不得报裁剪")
    banner = box(-88, 60, 771, 134, px_w=1940)
    fs = run([page_of(banner, index=1), page_of(portrait, index=2)])
    check(not fs, f"封面横幅是版式装饰，不应报裁剪，实际 {[f.message for f in fs]}")

    print("[漏报] 只截了一行表格的条带（比例 6）必须命中")
    strip = box(60, 300, 470, 78, px_w=1400)
    fs = run([blank(), page_of(strip)])
    check(len(fs) == 1 and fs[0].code == "C1", f"应产出 1 条 C1，实际 {[f.code for f in fs]}")
    check("条带" in fs[0].evidence[0].note, f"证据应写明条带，实际「{fs[0].evidence[0].note}」")

    print("[漏报] 只截了一条竖边的窄条（比例 0.30）必须命中")
    sliver = box(60, 200, 120, 400, px_w=300)
    fs = run([blank(), page_of(sliver)])
    check(len(fs) == 1 and fs[0].code == "C1", f"应产出 C1，实际 {[f.code for f in fs]}")

    print("[漏报] 图块超出纸张边界（被裁掉）必须命中，且理由写「越界」")
    clipped = box(400, 700, 400, 300, px_w=1200)        # x1=800 > 595，y1=1000 > 842
    fs = run([blank(), page_of(clipped)])
    check(len(fs) == 1 and fs[0].code == "C1", f"应产出 C1，实际 {[f.code for f in fs]}")
    check("超出纸张边界" in fs[0].evidence[0].note,
          f"证据应写明超出纸张边界，实际「{fs[0].evidence[0].note}」")

    print("[口径] 页眉 logo / 小图标不计入截图，也不产生结论")
    logo = box(40, 30, 120, 24, px_w=400)               # 面积 2400/500990 ≈ 0.5%
    fs = run([blank(), page_of(logo)])
    check(not fs, "小图标不应参与裁剪判定")
    check(not rules.shot_images(page_of(logo)), "小图标不应算截图级图块")

    print("\n全部通过：裁剪只看图自身比例与是否越界，不看占多宽。")


if __name__ == "__main__":
    main()
