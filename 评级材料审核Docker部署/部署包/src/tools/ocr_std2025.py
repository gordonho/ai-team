# -*- coding: utf-8 -*-
"""把官方《智慧医疗分级评价方法及标准（2025版）》扫描件 OCR 成结构化文本。

扫描件特性（实测，踩过的坑都在这里）：
- 54 页，无文字层，整页一张图，page.rotation=90，xref 有损坏（MuPDF 刷 warning，可忽略）
- **同一份文件混了两种方向**：
  · 正文页（p1-p10）要**逆时针旋转 90°** 才正向
  · 附表页（p11-p54，宽表横置在竖版纸上）**原始方向就是正的**，再转反而倒
  ⇒ 必须逐页判定方向。
- 方向判据（前两版都翻车过，记录在此）：
  ① 首版全册固定 90° → 表格页全废
  ② 改按“汉字数多者胜” → **失效**：错方向的乱码同样是汉字（氓/喁/瀠/怄…），
     计数反而更高；表格页 25 页全判错
  ③ 现在按**常用字命中率**：真实文本里高频字（的/一/是/系/统/医/疗/数/据…）占比 >0.5，
     乱码的命中率 <0.05，区分度极大
- 表格密排小字，除文本还要留**词级坐标**，供后续按列还原
  项目序号 / 工作角色 / 业务项目 / 项目代码 / 主要评价内容 / 数据质量评价内容
- 临时图**不逐页删除**：沙箱 safe-delete 守卫在单回合删除超过 ~50 次后直接拦死进程，
  改为固定路径覆盖写（.jpg，体积小），结束时保留，不做批量删除

输出：
  data/std2025_src/pages/pNN.json   每页 {page, rotate, w, h, dpi, lines[], words[]}
  data/std2025_src/pages/pNN.txt    选中方向的纯文本
  data/std2025_src/all.txt          全书按页拼接
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pymupdf
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import ocr as ocr_mod  # noqa: E402

SRC = r"C:\Users\user\Desktop\国家卫生健康委医政司关于征求智慧医疗分级评价方法及标准（2025版）意见的函(1).pdf"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "std2025_src")
PAGES = os.path.join(OUT, "pages")
WORK = os.path.join(OUT, "_work")
DPI = 300
CANDIDATES = (0, 90)        # PIL rotate 正角 = 逆时针

# 高频汉字（公文/标准文本＋本领域术语），用于方向判定打分
COMMON = (
    "的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严龙飞"
    "病历医疗医院患者科室门诊急诊住院医师护士药房检验检查影像手术麻醉护理管理部门质量数据系统功能应用水平分级评价指标角色项目内容要求管理安全隐私权限审计闭环提醒警示模板字典接口集成共享交换"
)

_common_set = set(COMMON)
_CJK = re.compile(r"[\u4e00-\u9fff]")


def quality(text: str) -> float:
    """常用字占全部汉字的比例。真实中文文本 >0.5；错方向乱码 <0.1。"""
    cjk = _CJK.findall(text)
    if not cjk:
        return 0.0
    hit = sum(1 for c in cjk if c in _common_set)
    return hit / len(cjk)


def _render(page_no: int, angle: int, path: str) -> tuple[int, int]:
    """直接从 pixmap 内存转 PIL，不落中间 PNG（避免产生上百个临时文件）。"""
    with pymupdf.open(SRC) as d:
        pix = d[page_no - 1].get_pixmap(dpi=DPI, colorspace=pymupdf.csRGB, alpha=False)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if angle:
        im = im.rotate(angle, expand=True)
    im.save(path, quality=92)
    return im.size


def _payload(page_no: int, angle: int, w: int, h: int, lines) -> dict:
    return {
        "page": page_no, "rotate": angle, "w": w, "h": h, "dpi": DPI,
        "lines": [{"text": ln.text, "x0": round(ln.x0, 1), "y0": round(ln.y0, 1),
                   "x1": round(ln.x1, 1), "y1": round(ln.y1, 1)} for ln in lines],
        "words": [{"t": w_.text, "x0": round(w_.x0, 1), "y0": round(w_.y0, 1),
                   "x1": round(w_.x1, 1), "y1": round(w_.y1, 1)}
                  for ln in lines for w_ in ln.words],
    }


def one(page_no: int) -> tuple[int, int, float, str]:
    best = None
    for angle in CANDIDATES:
        path = os.path.join(WORK, f"p{page_no:02d}_{angle}.jpg")
        w, h = _render(page_no, angle, path)
        got = ocr_mod.ocr_png(path, dpi=DPI)
        if not got:
            continue
        text, lines, _ms = got
        q = quality(text)
        if best is None or q > best[0]:
            best = (q, angle, w, h, text, lines)
    if best is None:
        return page_no, -1, 0.0, "OCR 无返回"
    q, angle, w, h, text, lines = best
    with open(os.path.join(PAGES, f"p{page_no:02d}.json"), "w", encoding="utf-8") as f:
        json.dump(_payload(page_no, angle, w, h, lines), f, ensure_ascii=False, indent=1)
    with open(os.path.join(PAGES, f"p{page_no:02d}.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    return page_no, angle, q, ""


def main():
    os.makedirs(PAGES, exist_ok=True)
    os.makedirs(WORK, exist_ok=True)
    force = "--force" in sys.argv
    only = [int(x) for x in sys.argv[1:] if x.isdigit()]
    with pymupdf.open(SRC) as d:
        total = d.page_count
    if only:
        todo = only
    else:
        todo = [i for i in range(1, total + 1)
                if force or not os.path.exists(os.path.join(PAGES, f"p{i:02d}.json"))]
    print(f"总 {total} 页，待识别 {len(todo)} 页，dpi={DPI}，候选角度={CANDIDATES}", flush=True)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(one, n): n for n in todo}
        for k, fut in enumerate(as_completed(futs), 1):
            n = futs[fut]
            try:
                pno, angle, q, err = fut.result()
                print(f"  [{k}/{len(todo)}] p{pno:02d} 方向={angle}° 常用字率={q:.2f} "
                      f"{err} ({time.time() - t0:.0f}s)", flush=True)
            except Exception as e:
                print(f"  p{n} 失败：{type(e).__name__}: {e}", flush=True)

    allp = []
    for i in range(1, total + 1):
        fp = os.path.join(PAGES, f"p{i:02d}.txt")
        t = open(fp, encoding="utf-8").read() if os.path.exists(fp) else ""
        rot, q = 0, 0.0
        jp = os.path.join(PAGES, f"p{i:02d}.json")
        if os.path.exists(jp):
            rot = json.load(open(jp, encoding="utf-8")).get("rotate", 0)
        q = quality(t)
        allp.append(f"\n===== PAGE {i} (rot{rot} q={q:.2f}) =====\n{t}")
    out = os.path.join(OUT, "all.txt")
    with open(out, "w", encoding="utf-8") as f:
        f.write("".join(allp))
    print(f"完成：{total} 页 / {sum(len(x) for x in allp)} 字 → {out}  "
          f"用时 {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
