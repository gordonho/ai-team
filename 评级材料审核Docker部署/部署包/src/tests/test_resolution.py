# -*- coding: utf-8 -*-
"""截图清晰度判定的回归用例（合成页面，不依赖真实 PDF）。

要守住的三件事：
  1. 「显示占比小」与「源分辨率不足」必须分开报——前者放大即可，后者放大无效；
  2. 只要源像素够，显示窄就**不许**报「分辨率低」（这是本轮修掉的误报）；
  3. 拿不到源像素时（老缓存对象 px_w=0）不许凭空报低分辨率。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import rules
from core.models import Doc, ImageBox, Page


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print(f"  ok  {msg}")


CFG = rules.load_cfg(os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "rules", "rules.yaml"))


def run(pages: list[Page]) -> list:
    doc = Doc(name="测试材料.pdf", path="", pages=pages, page_count=len(pages))
    return rules.rule_c_resolution({"docs": [doc], "cfg": CFG})


def img(page_w: float, disp_w_pt: float, px_w: int) -> Page:
    """造一页：页宽 page_w pt，主截图显示 disp_w_pt 宽，源图 px_w 像素。"""
    return Page(index=1, width=page_w, height=disp_w_pt * 0.7,
                images=[ImageBox(50.0, 80.0, 50.0 + disp_w_pt, 80.0 + disp_w_pt * 0.7,
                                 px_w=px_w, px_h=int(px_w * 0.7))])


def main() -> None:
    print("[C8] 显示窄但源像素充足 → 只报「占比偏小」，且说明可放大")
    # 486px 显示在 188.5pt（2.6in）宽 → 有效 186dpi，折算 251px@96dpi
    fs = run([img(595.0, 188.5, 486)])
    codes = sorted(f.code for f in fs)
    check(codes == ["C8"], f"应只产出 C8，实际 {codes}")
    check("占比偏小" in fs[0].title, f"标题应为「占比偏小」，实际「{fs[0].title}」")
    check("拉宽" in fs[0].advice and "不必重新截图" in fs[0].advice,
          "建议应指向「把图拉宽」而不是重新截图")
    check("186dpi" in fs[0].evidence[0].note or "185dpi" in fs[0].evidence[0].note,
          f"证据应标出有效 DPI，实际「{fs[0].evidence[0].note}」")

    print("[C8b] 铺满版心但源像素不足 → 报「源分辨率不足」，且说明放大无效")
    # 700px 铺到 767pt（10.65in）→ 有效 66dpi，折算 1023px@96dpi（宽度达标）
    fs = run([img(595.0, 767.0, 700)])
    codes = sorted(f.code for f in fs)
    check(codes == ["C8b"], f"应只产出 C8b，实际 {codes}")
    check("分辨率不足" in fs[0].title, f"标题应为「源分辨率不足」，实际「{fs[0].title}」")
    check("放大无效" in fs[0].advice, "建议必须说明放大无效、要重新获取")
    check("700px" in fs[0].message, f"结论里应写出源图像素，实际「{fs[0].message}」")

    print("[两侧都偏] 显示窄 + 源像素低 → 两条都给，且 C8 的证据提示放大更糊")
    fs = run([img(595.0, 300.0, 400)])
    codes = sorted(f.code for f in fs)
    check(codes == ["C8", "C8b"], f"应同时产出 C8/C8b，实际 {codes}")
    c8 = [f for f in fs if f.code == "C8"][0]
    check("发虚" in c8.evidence[0].note or "重截" in c8.evidence[0].note,
          f"C8 证据应提示放大后发虚，实际「{c8.evidence[0].note}」")

    print("[对照] 显示够宽 + 有效 DPI 达标 → 不出结论")
    # 1920px 显示在 600pt（8.33in）→ 230dpi，折算 800px@96dpi
    fs = run([img(595.0, 600.0, 1920)])
    check(not fs, f"清晰的截图不应报任何结论，实际 {[f.code for f in fs]}")

    print("[降级] 拿不到源像素（老缓存 px_w=0）→ 只按显示宽度判，不臆断低分辨率")
    fs = run([img(595.0, 188.5, 0)])
    codes = sorted(f.code for f in fs)
    check(codes == ["C8"], f"只应有 C8，实际 {codes}")
    check("有效" not in fs[0].evidence[0].note,
          f"源像素未知时不得写有效 DPI，实际「{fs[0].evidence[0].note}」")

    print("[边界] 页面无图 / 阈值附近 → 不误报")
    check(not run([Page(index=1, width=595.0, height=842.0)]), "无图页不应出结论")
    check(not run([img(595.0, 767.0, 1600)]),
          "767pt 宽、1600px 源图（150dpi）刚好达标，不应报低分辨率")

    print("\n全部通过：显示占比 与 源分辨率 已分离判定。")


if __name__ == "__main__":
    main()
