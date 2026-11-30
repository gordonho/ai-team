# -*- coding: utf-8 -*-
"""OCR 选型实测：把真实报销单模板渲染成 A4 图，跑三家 OCR，统计字段/值召回。

用法：
    python3 产品/run_ocr.py
依赖：xlrd, Pillow, rapidocr_onnxruntime, tesseract(带 chi_sim)
输出：/tmp/ocr_out/ 下的图与识别文本 + 屏幕上的 JSON 数字

测试集：模板样本/南京审计大学-...-新版结构.xls 的「23.差旅费报销必填」
A 空白模板 / B 填入样例值 / C B 再劣化（缩小+旋转+JPEG+模糊），模拟手机拍照下限
"""
import os, re, json, subprocess, time
import xlrd
from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
XLS = os.path.join(HERE, "..", "模板样本", "南京审计大学-财务报销表格总表-23张表-新版结构.xls")
# 用 tempfile.gettempdir()：它尊重 TMPDIR，沙箱下 /tmp 可能对子进程不可见
import tempfile
OUT = os.environ.get("OCR_OUT") or os.path.join(tempfile.gettempdir(), "ocr_out")
FONT = "/System/Library/Fonts/Hiragino Sans GB.ttc"
os.makedirs(OUT, exist_ok=True)

# 样例值：只填空格，不动表头
FILL = {
    (1, 1): "张明远", (2, 1): "副教授", (3, 1): "无", (4, 1): "全国高校财务信息化年会",
    (6, 0): "2026-11-10", (6, 1): "南京", (6, 2): "2026-11-10", (6, 3): "北京", (6, 4): "高铁", (6, 5): "443.5",
    (7, 0): "2026-11-12", (7, 1): "北京", (7, 2): "2026-11-12", (7, 3): "南京", (7, 4): "高铁", (7, 5): "443.5",
    (17, 1): "2", (17, 2): "2", (17, 5): "1300",
    (18, 1): "1", (18, 2): "3", (18, 5): "300",
    (19, 1): "1", (19, 2): "3", (19, 5): "240",
    (20, 1): "1", (20, 2): "2", (20, 5): "60",
    (24, 5): "2787",
}
COLW = [200, 230, 130, 130, 230, 150]
ROWH, MARGIN_X, MARGIN_Y = 52, 70, 90
W = MARGIN_X * 2 + sum(COLW)
H = 1754

FIELDS = ["出差人姓名", "出差人职称", "校外人员请备注", "出差事由",
          "出发日期", "出发城市", "到达日期", "到达城市", "交通工具", "金额",
          "其他费用项", "人数", "天数", "备注说明",
          "住宿费", "伙食补助", "交通补助", "市内交通费", "总计金额"]
VALUES = ["张明远", "副教授", "2026-11-10", "北京", "南京", "高铁", "443.5", "1300", "300", "240", "2787"]


def render(fill: bool, path: str) -> str:
    sh = xlrd.open_workbook(XLS).sheet_by_name("23.差旅费报销必填")
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f_t, f_s = ImageFont.truetype(FONT, 30), ImageFont.truetype(FONT, 17)
    title = str(sh.cell_value(0, 0)).strip()
    d.text(((W - d.textlength(title, font=f_t)) / 2, MARGIN_Y - 44), title, font=f_t, fill="black")
    box_rows = set(range(5, 21)) | {24}
    for r in range(sh.nrows):
        for c in range(sh.ncols):
            v = str(sh.cell_value(r, c)).strip()
            if fill and (r, c) in FILL:
                v = FILL[(r, c)]
            x0 = MARGIN_X + sum(COLW[:c]); y0 = MARGIN_Y + r * ROWH
            x1, y1 = x0 + COLW[c], y0 + ROWH
            if r in box_rows:
                d.rectangle([x0, y0, x1, y1], outline=(90, 90, 90), width=1)
            if not v:
                continue
            lines, cur = [], ""
            for ch in v.replace("\n", " "):
                if d.textlength(cur + ch, font=f_s) > COLW[c] - 14:
                    lines.append(cur); cur = ch
                else:
                    cur += ch
            lines.append(cur)
            yy = y0 + (ROWH - len(lines) * 24) / 2
            for ln in lines[:3]:
                d.text((x0 + 7, yy), ln, font=f_s, fill="black"); yy += 24
    img.save(path)
    return path


def norm(s: str) -> str:
    return re.sub(r"[\s\u3000:：|,，.。()（）/\\-]", "", s)


def hit(text: str, cands):
    t = norm(text)
    return [x for x in cands if norm(x) in t]


def score(tag, txt, fs, vs):
    hf, hv = hit(txt, fs), hit(txt, vs)
    return {"场景": tag, "字段": f"{len(hf)}/{len(fs)}", "值": f"{len(hv)}/{len(vs)}",
            "缺字段": [x for x in fs if x not in hf], "缺值": [x for x in vs if x not in hv]}


def run_tesseract(path, lang, tag):
    r = subprocess.run(["tesseract", path, "stdout", "-l", lang, "--psm", "6"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    open(f"{OUT}/tess_{lang}_{tag}.txt", "w").write(r.stdout)
    return r.stdout


def run_rapid(path):
    from rapidocr_onnxruntime import RapidOCR
    eng = RapidOCR()
    t0 = time.time(); out, _ = eng(path); dt = time.time() - t0
    return "\n".join(x[1] for x in out) if out else "", round(dt, 2)


def main():
    a = render(False, f"{OUT}/A_空白.png")
    b = render(True, f"{OUT}/B_填写.png")
    im = Image.open(b); w, h = im.size
    c = f"{OUT}/C_拍照模拟.jpg"
    (im.resize((int(w * .6), int(h * .6)), Image.Resampling.LANCZOS)
       .rotate(2.5, expand=True, fillcolor="white")
       .filter(ImageFilter.GaussianBlur(.6))).save(c, quality=45)

    res = []
    for tag, p in [("A空白", a), ("B填写", b), ("C拍照", c)]:
        if tag != "C拍照":
            res.append({"引擎": "tesseract/eng", **score(tag, run_tesseract(p, "eng", tag), FIELDS, VALUES)})
            res.append({"引擎": "tesseract/chi_sim", **score(tag, run_tesseract(p, "chi_sim", tag), FIELDS, VALUES)})
        txt, dt = run_rapid(p)
        open(f"{OUT}/rapid_{tag}.txt", "w").write(txt)
        res.append({"引擎": "rapidocr", "耗时秒": dt, **score(tag, txt, FIELDS, VALUES)})
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
