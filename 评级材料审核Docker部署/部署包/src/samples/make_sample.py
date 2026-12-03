# -*- coding: utf-8 -*-
"""生成一套带典型缺陷的自测材料（模拟真实医院的评级申报文件）。

缺陷是按《2026 年电子病历评级常见问题》里列出的高频扣分点刻意埋进去的：
无书签目录、测试账号、局部裁剪截图、身份证未脱敏、报告单无申请单、
统计期不足一个月、危急值缺处置环节、条款缺失。
"""
from __future__ import annotations

import os

import pymupdf
from PIL import Image, ImageDraw, ImageFont

def _out_base() -> str:
    """输出目录：默认脚本同级；打包成 exe 后写只读解包目录会失败，改写到 data/samples。"""
    import sys

    env = (os.environ.get("ZSAUDIT_SAMPLE_DIR") or "").strip()
    if env:
        return env
    if getattr(sys, "frozen", False):
        from core import paths as _paths

        return _paths.writable("samples")
    return os.path.dirname(os.path.abspath(__file__))


BASE = _out_base()
TMP = os.path.join(BASE, ".tmp")
os.makedirs(TMP, exist_ok=True)

# 中文字体按平台依次探测：Windows / macOS / Linux 都能生成示例材料
_FONT_R = ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
           "/System/Library/Fonts/PingFang.ttc",
           "/System/Library/Fonts/STHeiti Light.ttc",
           "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
           "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
           "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
           "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf")
_FONT_B = ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf",
           "/System/Library/Fonts/PingFang.ttc",
           "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
           "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
           "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf")


def _pick(cands: tuple[str, ...]) -> str:
    for c in cands:
        if os.path.exists(c):
            return c
    return ""


FONT = _pick(_FONT_R)
FONTB = _pick(_FONT_B)


def f(size, bold=False):
    path = FONTB if bold else FONT
    if path:
        return ImageFont.truetype(path, size)
    # 无中文字体时退回内置位图字体：字形不准但脚本仍能跑完，不会因环境报错
    return ImageFont.load_default()


def shot(title: str, rows: list[list[str]], header: list[str],
         user: str = "张医生", dept: str = "心内科",
         when: str = "2026-11-29 09:15", size=(1600, 1000),
         footer: str = "") -> str:
    """画一张假的 HIS 界面截图。"""
    w, h = size
    im = Image.new("RGB", (w, h), "#f2f4f7")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, w, 46], fill="#1f3a5f")
    d.text((16, 12), "XX市第一人民医院", font=f(22, True), fill="white")
    d.text((w - 420, 14), f"{user} | {dept} | {when}", font=f(17), fill="#d6e4f5")
    d.text((16, 62), title, font=f(24, True), fill="#1f3a5f")
    d.rectangle([0, 100, w, 132], fill="#e4e9f0")
    for i, m in enumerate(["文件", "编辑", "视图", "业务", "查询", "帮助"]):
        d.text((22 + i * 74, 106), m, font=f(16), fill="#33475b")
    top = 150
    colw = int((w - 40) / max(len(header), 1))
    d.rectangle([20, top, w - 20, top + 38], fill="#dbe4f0")
    for i, hcell in enumerate(header):
        d.text((30 + i * colw, top + 9), hcell, font=f(17, True), fill="#22344a")
    d.line([20, top + 38, w - 20, top + 38], fill="#9fb3cc", width=2)
    y = top + 48
    for r in rows:
        for i, cell in enumerate(r):
            d.text((30 + i * colw, y), str(cell), font=f(16), fill="#1c1f23")
        y += 40
        d.line([20, y - 8, w - 20, y - 8], fill="#e2e6ec", width=1)
    d.rectangle([0, h - 42, w, h], fill="#e4e9f0")
    d.text((16, h - 34), footer or "已连接 HIS 生产库  |  操作成功", font=f(15), fill="#33475b")
    d.text((w - 200, h - 34), when, font=f(15), fill="#33475b")
    out = os.path.join(TMP, f"shot_{abs(hash((title, user, str(rows)))) % 10 ** 8}.png")
    im.save(out)
    return out


def text_page(pdf, lines: list[tuple[str, int, float]], title: str = ""):
    page = pdf.new_page(width=595, height=842)
    y = 70
    if title:
        page.insert_text((56, y), title, fontname="china-s", fontsize=17, color=(0.12, 0.2, 0.32))
        y += 34
    for text, size, indent in lines:
        page.insert_text((56 + indent, y), text, fontname="china-s", fontsize=size,
                         color=(0.12, 0.12, 0.14))
        y += size * 1.85
    return page


def shot_page(pdf, png: str, width_ratio: float = 0.92, caption: str = ""):
    page = pdf.new_page(width=595, height=842)
    page.insert_text((56, 60), caption, fontname="china-s", fontsize=11,
                     color=(0.35, 0.35, 0.38))
    im = Image.open(png)
    w = 595 * width_ratio
    h = w * im.height / im.width
    x0 = (595 - w) / 2
    page.insert_image(pymupdf.Rect(x0, 80, x0 + w, 80 + h), filename=png)
    return page


def build_basic() -> str:
    path = os.path.join(BASE, "示例_基本项.pdf")
    pdf = pymupdf.open()
    cover = pdf.new_page(width=595, height=842)
    cover.insert_text((150, 250), "XX市第一人民医院", fontname="china-s", fontsize=24)
    cover.insert_text((120, 300), "电子病历系统应用水平分级评价", fontname="china-s", fontsize=17)
    cover.insert_text((230, 340), "基 本 项", fontname="china-s", fontsize=20)
    cover.insert_text((190, 420), "编制日期：2026年11月", fontname="china-s", fontsize=12)

    text_page(pdf, [("一、病房医嘱处理 ………………………………… 第 3 页", 12, 0),
                    ("二、病房护理 ……………………………………… 第 4 页", 12, 0),
                    ("三、检验报告查阅 ………………………………… 第 5 页", 12, 0),
                    ("四、危急值提醒 …………………………………… 第 6 页", 12, 0)], title="目　录")

    # 3.1 正常条款
    text_page(pdf, [("3.1 病房医嘱处理", 13, 0),
                    ("实现方式说明：医师在住院医生站开立长期/临时医嘱，系统按药品字典校验",
                     10, 12),
                    ("剂量与配伍禁忌，护士在移动护理端扫码执行并回写执行时间与执行人。",
                     10, 12),
                    ("截图说明：图 3.1-1 为住院医生站医嘱开立界面，展示药品字典调用、",
                     10, 12),
                    ("医嘱状态流转与申请单号；图 3.1-2 为病区护士扫码执行记录。",
                     10, 12)], title="")
    png = shot("住院医嘱管理", header=["申请单号", "医嘱内容", "开始时间", "状态", "医师"],
               rows=[["SQ20261129001", "注射用头孢曲松钠 2g", "2026-11-29 08:30", "已执行", "张医生"],
                     ["SQ20261129002", "0.9%氯化钠注射液 250ml", "2026-11-29 08:35", "已执行", "张医生"],
                     ["SQ20261129003", "血常规", "2026-11-29 09:02", "已执行", "张医生"]],
               footer="患者：李某某  病案号 BA000123  已连接 HIS 生产库")
    shot_page(pdf, png, 0.92, "图 3.1-1 住院医生站医嘱开立")

    # 3.2 埋缺陷：测试账号 + 身份证未脱敏 + 局部裁剪
    text_page(pdf, [("3.2 病房护理", 13, 0),
                    ("实现方式说明：护理文书结构化录入，生命体征自动写入体温单。", 10, 12),
                    ("截图说明：图 3.2-1 为护理记录单。", 10, 12)])
    png2 = shot("护理记录单（局部）", user="test01", dept="测试科室",
                header=["姓名", "身份证号", "体温", "脉搏", "记录时间"],
                rows=[["李某某", "110101199001011234", "36.8", "78", "2026-11-29 06:00"],
                      ["李某某", "110101199001011234", "37.1", "82", "2026-11-29 10:00"]],
                size=(720, 460), footer="操作员：test01（测试账号）")
    shot_page(pdf, png2, 0.58, "图 3.2-1 护理记录单")

    # 4.1 埋缺陷：只有报告单号，没有申请单号
    text_page(pdf, [("4.1 检验报告查阅", 13, 0),
                    ("实现方式说明：临床医生站可调阅检验报告，支持趋势图与参考范围提示。", 10, 12),
                    ("截图说明：图 4.1-1 为检验报告查阅界面。", 10, 12)])
    png3 = shot("检验报告查阅", header=["报告单号", "项目", "结果", "参考范围", "报告时间"],
                rows=[["BG20261128007", "白细胞计数", "9.8", "3.5-9.5", "2026-11-28 15:20"],
                      ["BG20261128007", "中性粒细胞%", "78.2", "40-75", "2026-11-28 15:20"],
                      ["BG20261128008", "血红蛋白", "132", "130-175", "2026-11-28 15:22"]],
                footer="已连接 LIS 生产库")
    shot_page(pdf, png3, 0.92, "图 4.1-1 检验报告查阅")

    # 4.2 埋缺陷：危急值无处置闭环
    text_page(pdf, [("4.2 危急值提醒", 13, 0),
                    ("实现方式说明：检验科审核报告时触发危急值规则，系统向临床推送提醒。", 10, 12),
                    ("截图说明：图 4.2-1 为危急值提醒弹窗。", 10, 12),
                    ("备注：危急值登记以科室登记本为主，系统仅做提示。", 10, 12)])
    png4 = shot("危急值提醒", header=["患者", "项目", "结果", "危急值范围", "提醒时间"],
                rows=[["李某某", "血钾", "6.8", "3.5-5.3", "2026-11-28 15:25"]],
                size=(1000, 700), footer="危急值已弹出提醒")
    shot_page(pdf, png4, 0.86, "图 4.2-1 危急值提醒")

    pdf.save(path)
    pdf.close()
    return path


def build_option() -> str:
    path = os.path.join(BASE, "示例_选择项.pdf")
    pdf = pymupdf.open()
    cover = pdf.new_page(width=595, height=842)
    cover.insert_text((150, 250), "XX市第一人民医院", fontname="china-s", fontsize=24)
    cover.insert_text((120, 300), "电子病历系统应用水平分级评价", fontname="china-s", fontsize=17)
    cover.insert_text((230, 340), "选 择 项", fontname="china-s", fontsize=20)
    cover.insert_text((190, 420), "编制日期：2026年11月", fontname="china-s", fontsize=12)
    text_page(pdf, [("5.1 门诊就诊流程 ………………………………… 第 3 页", 12, 0)], title="目　录")
    text_page(pdf, [("5.1 门诊就诊流程", 13, 0),
                    ("实现方式说明：门诊挂号、就诊、开方、收费、发药全流程电子化，", 10, 12),
                    ("门诊电子病历结构化记录主诉、现病史、诊断。", 10, 12),
                    ("截图说明：图 5.1-1 为门诊医生站界面。", 10, 12)])
    png = shot("门诊医生站", user="王医生", dept="门诊部",
               header=["就诊号", "主诉", "诊断", "开单科室", "就诊时间"],
               rows=[["MZ20261129011", "咳嗽3天", "急性支气管炎", "门诊部", "2026-11-29 09:40"]],
               footer="患者：赵某某  病案号 BA000456  已连接 HIS 生产库")
    shot_page(pdf, png, 0.92, "图 5.1-1 门诊医生站")
    pdf.save(path)
    pdf.close()
    return path


def build_quality() -> str:
    path = os.path.join(BASE, "示例_数据质量.pdf")
    pdf = pymupdf.open()
    cover = pdf.new_page(width=595, height=842)
    cover.insert_text((150, 250), "XX市第一人民医院", fontname="china-s", fontsize=24)
    cover.insert_text((120, 300), "电子病历系统应用水平分级评价", fontname="china-s", fontsize=17)
    cover.insert_text((230, 340), "数 据 质 量", fontname="china-s", fontsize=20)
    cover.insert_text((190, 420), "编制日期：2026年11月", fontname="china-s", fontsize=12)
    text_page(pdf, [("6.1 数据质量评估", 13, 0),
                    ("实现方式说明：按国家数据质量评估脚本在正式库执行，统计完整性、", 10, 12),
                    ("一致性、及时性指标。", 10, 12),
                    ("截图说明：图 6.1-1 为数据质量统计结果，统计区间 2026-11-27 至 2026-11-29。",
                     10, 12)], title="")
    png = shot("数据质量统计", user="信息科", dept="信息科",
               header=["指标", "分子", "分母", "系数", "统计日期"],
               rows=[["病案首页完整性", "1180", "1200", "0.983", "2026-11-29"],
                     ["医嘱一致性", "2310", "2400", "0.962", "2026-11-28"]],
               footer="脚本版本 V3.2  正式库执行")
    shot_page(pdf, png, 0.92, "图 6.1-1 数据质量统计结果")
    pdf.save(path)
    pdf.close()
    return path


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="", help="输出目录（默认脚本同级或 data/samples）")
    a = ap.parse_args()
    if a.out:
        BASE = os.path.abspath(a.out)
        os.makedirs(BASE, exist_ok=True)
        TMP = os.path.join(BASE, ".tmp")
        os.makedirs(TMP, exist_ok=True)
    paths = [build_basic(), build_option(), build_quality()]
    for p in paths:
        print("生成:", p)
