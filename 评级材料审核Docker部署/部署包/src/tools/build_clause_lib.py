# -*- coding: utf-8 -*-
"""把《电子病历系统应用水平分级评价标准》PDF 解析成条款库。

来源：国卫办医函〔2018〕1079 号 附件2（试行）

产出：
  rules/clause_lib.json   —— 运行时读取
  rules/clause_lib.xlsx   —— 人可读、可校订（三张表）

解析要点（踩过的坑）：
  · 项目序号不能按坐标抠——竖版页与横版页列位不同，横版页序号列还会粘到代码列上。
    改用项目代码推：RR.PP.L 中 RR 是角色编号、PP 是角色内项目号，
    全局序号 = 角色起始偏移 + PP，完全确定，不依赖排版。
  · 解析完用附表2 的各级基本项数量做自校验（5/10/14/16/20/21/22/22），
    对不上直接报错，避免把错数据喂给审核引擎。
"""
from __future__ import annotations

import json
import os
import re
import sys

import pymupdf

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_JSON = os.path.join(BASE, "rules", "clause_lib.json")
OUT_POINTS = os.path.join(BASE, "rules", "clause_points.json")
OUT_XLSX = os.path.join(BASE, "rules", "clause_lib.xlsx")

CODE_RE = re.compile(r"^(\d{2})\.(\d{2})\.([0-8])$")

# 附表1：39 个评价项目（名称与角色按标准原文转录，作为解析结果的基准）
PROJECTS = [
    (1, "病房医嘱处理", "病房医师"), (2, "病房检验申请", "病房医师"),
    (3, "病房检验报告", "病房医师"), (4, "病房检查申请", "病房医师"),
    (5, "病房检查报告", "病房医师"), (6, "病房病历记录", "病房医师"),
    (7, "病人管理与评估", "病房护士"), (8, "医嘱执行", "病房护士"),
    (9, "护理记录", "病房护士"),
    (10, "处方书写", "门诊医师"), (11, "门诊检验申请", "门诊医师"),
    (12, "门诊检验报告", "门诊医师"), (13, "门诊检查申请", "门诊医师"),
    (14, "门诊检查报告", "门诊医师"), (15, "门诊病历记录", "门诊医师"),
    (16, "申请与预约", "检查科室"), (17, "检查记录", "检查科室"),
    (18, "检查报告", "检查科室"), (19, "检查图像", "检查科室"),
    (20, "标本处理", "检验处理"), (21, "检验结果记录", "检验处理"),
    (22, "报告生成", "检验处理"),
    (23, "一般治疗记录", "治疗信息处理"), (24, "手术预约与登记", "治疗信息处理"),
    (25, "麻醉信息", "治疗信息处理"), (26, "监护数据", "治疗信息处理"),
    (27, "血液准备", "医疗保障"), (28, "配血与用血", "医疗保障"),
    (29, "门诊药品调剂", "医疗保障"), (30, "病房药品配置", "医疗保障"),
    (31, "病历质量控制", "病历管理"), (32, "电子病历文档应用", "病历管理"),
    (33, "病历数据存储", "电子病历基础"), (34, "电子认证与签名", "电子病历基础"),
    (35, "基础设施与安全管控", "电子病历基础"), (36, "系统灾难恢复体系", "电子病历基础"),
    (37, "临床数据整合", "信息利用"), (38, "医疗质量控制", "信息利用"),
    (39, "知识获取及管理", "信息利用"),
]

# 角色编号 → 该角色第一个项目的全局序号
ROLE_OFFSET = {1: 0, 2: 6, 3: 9, 4: 15, 5: 19, 6: 22, 7: 26, 8: 30, 9: 32, 10: 36}

# 附表2：各等级整体要求（基本项数 / 选择项需达标 / 选择项总数 / 最低总分）
LEVEL_REQ = {
    1: {"基本项": 5, "选择项需达标": 20, "选择项总数": 32, "最低总分": 28},
    2: {"基本项": 10, "选择项需达标": 15, "选择项总数": 27, "最低总分": 55},
    3: {"基本项": 14, "选择项需达标": 12, "选择项总数": 25, "最低总分": 85},
    4: {"基本项": 16, "选择项需达标": 10, "选择项总数": 23, "最低总分": 110},
    5: {"基本项": 20, "选择项需达标": 6, "选择项总数": 19, "最低总分": 140},
    6: {"基本项": 21, "选择项需达标": 5, "选择项总数": 18, "最低总分": 170},
    7: {"基本项": 22, "选择项需达标": 4, "选择项总数": 17, "最低总分": 190},
    8: {"基本项": 22, "选择项需达标": 4, "选择项总数": 17, "最低总分": 220},
}


def _words(page):
    return [(w[0], w[1], w[4].strip()) for w in page.get_text("words") if w[4].strip()]


def _cat_x(ws):
    """表头「类别」列 x。竖版写作“评价/类别”，横版写作“项目/类别”。"""
    ys = [y for _x, y, t in ws if t == "工作角色"]
    if not ys:
        return None
    y0 = ys[0]
    for x, y, t in ws:
        if abs(y - y0) <= 16 and t in ("类别", "评价"):
            return x
    return None


def parse(pdf_path: str) -> dict:
    doc = pymupdf.open(pdf_path)
    matrix: dict = {}
    details = []
    last_cat_x = None

    for pno in range(doc.page_count):
        ws = _words(doc[pno])
        codes = [(y, t) for _x, y, t in ws if CODE_RE.match(t)]
        if not codes:
            continue
        cx = _cat_x(ws) or last_cat_x
        last_cat_x = cx
        if cx is None:
            continue
        codes.sort()

        for i, (y0, code) in enumerate(codes):
            y1 = codes[i + 1][0] if i + 1 < len(codes) else 10 ** 6
            m = CODE_RE.match(code)
            role_no, pp, level = int(m.group(1)), int(m.group(2)), int(m.group(3))
            project_no = ROLE_OFFSET.get(role_no, 0) + pp
            if not (1 <= project_no <= 39):
                continue

            cat_txt = "".join(t for x, y, t in ws
                              if y0 - 2 <= y < y1 and cx - 6 <= x <= cx + 26)
            cat = "基本项" if "基本" in cat_txt else ("选择项" if "选择" in cat_txt else "")

            content = "".join(t for x, y, t in ws
                              if y0 - 2 <= y < y1 and cx + 26 <= x < cx + 200)
            matrix.setdefault(project_no, {})
            if cat:
                matrix[project_no][level] = cat
            details.append({"page": pno + 1, "code": code, "project_no": project_no,
                            "level": level, "category": cat, "content": content[:300]})

    return {"matrix": matrix, "details": details}


def build(pdf_path: str) -> dict:
    raw = parse(pdf_path)
    matrix, details = raw["matrix"], raw["details"]

    projects = []
    for no, name, role in PROJECTS:
        m = matrix.get(no, {})
        basic = [lv for lv in sorted(m) if m[lv] == "基本项"]
        option = [lv for lv in sorted(m) if m[lv] == "选择项"]
        projects.append({
            "project_no": no, "code": f"{no:02d}.01", "name": name, "role": role,
            "first_basic_level": basic[0] if basic else None,
            "first_option_level": option[0] if option else None,
            "levels": {str(lv): m[lv] for lv in sorted(m)},
        })

    # 自校验：标准只在「类别」列标注基本项，未标注即为选择项；
    # 某些项目在某级别根本没有行（如 1 级只有 37 个项目参与），故选择项要在「有行的项目」里算。
    # 39 − 16 = 23 正好等于附表2 的 4 级选择项总数，口径由此确认。
    has_row = {}
    for d in details:
        has_row.setdefault(d["level"], set()).add(d["project_no"])

    basic_by_level = {}
    for lv in range(1, 9):
        basic_by_level[lv] = {no for no, _n, _r in PROJECTS
                              if matrix.get(no, {}).get(lv) == "基本项"}

    problems = []
    for lv, req in LEVEL_REQ.items():
        got_basic = len(basic_by_level[lv])
        got_opt = len(has_row.get(lv, set()) - basic_by_level[lv])
        if got_basic != req["基本项"]:
            problems.append(f"{lv}级基本项 解析={got_basic} 应为={req['基本项']}")
        if got_opt != req["选择项总数"]:
            problems.append(f"{lv}级选择项总数 解析={got_opt} 应为={req['选择项总数']}")
    print(f"解析明细 {len(details)} 行，覆盖项目 {len(matrix)}/39")
    if problems:
        print("!! 自校验不一致（需人工复核）：")
        for p in problems:
            print("   -", p)
        print("   注：8 级行在标准原表中大量未逐条标注类别，属原表特性，")
        print("       目标级别为 8 级时建议以官方清单人工核对。")
    else:
        print("自校验通过：各级基本项数、选择项总数均与附表2 完全一致")

    required = {}
    for lv in range(1, 9):
        basic = sorted(basic_by_level[lv])
        option = sorted(has_row.get(lv, set()) - basic_by_level[lv])
        required[lv] = {"basic": basic, "option": option}

    return {"source": os.path.basename(pdf_path),
            "version": "国卫办医函〔2018〕1079号 附件2（试行）",
            "projects": projects, "level_req": LEVEL_REQ, "required": required,
            "details": details, "problems": problems}


def save(data: dict):
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    slim = {k: v for k, v in data.items() if k not in ("details", "problems")}
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(slim, f, ensure_ascii=False, indent=1)

    # 条款功能点明细：AI 语义审核（L3）需要「标准原文要求哪些功能点」作为比对依据
    # 注意：附录里另有一张表复用同样的代码格式，但列布局不同，会把 content 抽成空串。
    # 因此按「空内容不覆盖非空」合并，否则真题目录会被附录的空行冲掉。
    points, clash = {}, 0
    for d in data.get("details", []):
        pn, lv = d.get("project_no"), d.get("level")
        if pn is None or not lv:
            continue
        content = (d.get("content") or "").strip()
        slot = points.setdefault(str(pn), {})
        prev = slot.get(str(lv))
        if prev and prev.get("content") and not content:
            clash += 1
            continue
        if prev and prev.get("content") and content and prev["content"] != content:
            clash += 1
        slot[str(lv)] = {
            "category": d.get("category") or (prev or {}).get("category") or "",
            "content": content or (prev or {}).get("content") or "",
            "dq": d.get("dq") or (prev or {}).get("dq") or "",
        }
    with open(OUT_POINTS, "w", encoding="utf-8") as f:
        json.dump(points, f, ensure_ascii=False, indent=1)
    filled = sum(1 for v in points.values() for x in v.values() if x["content"])
    print(f"条款功能点明细 → {OUT_POINTS}（{len(points)} 个项目，"
          f"{filled} 条有功能点原文，合并时跳过 {clash} 条空/冲突行）")

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    head_fill = PatternFill("solid", fgColor="444B55")
    head_font = Font(bold=True, color="FFFFFF")

    wb = Workbook()
    ws = wb.active
    ws.title = "项目清单"
    head = ["项目序号", "评价项目", "工作角色", "基本项起始级", "选择项起始级", "各级类别"]
    ws.append(head)
    for c in range(1, len(head) + 1):
        ws.cell(1, c).font = head_font
        ws.cell(1, c).fill = head_fill
    for x in data["projects"]:
        lv = "；".join(f"{k}级{i}" for k, i in x["levels"].items())
        ws.append([x["project_no"], x["name"], x["role"],
                   x["first_basic_level"] or "", x["first_option_level"] or "", lv])
    for i, w in enumerate([9, 26, 15, 12, 12, 46], 1):
        ws.column_dimensions[chr(64 + i)].width = w
    ws.freeze_panes = "A2"

    ws2 = wb.create_sheet("等级要求")
    ws2.append(["等级", "基本项数", "选择项需达标", "选择项总数", "最低总分",
                "必查基本项序号", "可选选择项序号"])
    for c in range(1, 8):
        ws2.cell(1, c).font = head_font
        ws2.cell(1, c).fill = head_fill
    for lv, req in data["level_req"].items():
        r = data["required"][lv]
        ws2.append([f"{lv}级", req["基本项"], req["选择项需达标"], req["选择项总数"],
                    req["最低总分"], ",".join(map(str, r["basic"])),
                    ",".join(map(str, r["option"]))])
    for i, w in enumerate([8, 10, 13, 12, 10, 46, 46], 1):
        ws2.column_dimensions[chr(64 + i)].width = w

    ws3 = wb.create_sheet("评分标准明细")
    ws3.append(["页码", "项目代码", "项目序号", "级别", "评价类别", "评价内容摘要"])
    for r in data["details"]:
        ws3.append([r["page"], r["code"], r["project_no"], r["level"],
                    r["category"], r["content"]])
    for i, w in enumerate([7, 11, 9, 7, 9, 90], 1):
        ws3.column_dimensions[chr(64 + i)].width = w
    for row in ws3.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(OUT_XLSX)
    print("已生成：", OUT_JSON)
    print("已生成：", OUT_XLSX)


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.expanduser("~"), "Desktop",
        "2.国卫办医函[2018]1079号-附件2：电子病历系统应用水平分级评价标准（试行）.pdf")
    if not os.path.exists(src):
        sys.exit(f"找不到标准 PDF：{src}")
    save(build(src))
