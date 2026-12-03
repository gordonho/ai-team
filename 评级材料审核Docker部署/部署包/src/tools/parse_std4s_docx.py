# -*- coding: utf-8 -*-
"""把《医院智慧服务分级评估标准体系（试行）》官方 docx 解析成规则包。

来源（国家卫生健康委官网原件，非扫描件、有文字层）：
    https://www.nhc.gov.cn/yzygj/c100068/201903/004a87a8eb3f48c48ffb120dab883c4f/files/1732873349492_13398.docx
    国卫办医函〔2019〕236 号，2019-03-06 印发，附 3 个附件：
      附件1 评估项目（5 类别 17 业务项目 + 应用评估口径）
      附件2 评估基本要求（各级 基本项数 / 选择项数 / 最低总分）
      附件3 具体要求（17 项目 × 0—5 级的功能要求，按等级分行、同级多行为多个功能点）

产出：
    rules/standard_4s.json        元信息 + 项目清单 + 附件2 门槛 + 评分方法
    rules/standard_4s_items.json  功能点矩阵：17 项目 × 0—5 级，含 basic 标注

⚠️ 关于 docx 与扫描件的差别（这次省了很多事）
    2025 版拿到的是扫描件，只能逐页 OCR + 用几何还原表格，误差要一条条核对；
    这份 2019 标准官网直接给 docx，表格结构完整，直接读 python-docx 即可，
    基本不存在识别误差。**不要**退回图像 OCR。

⚠️ 附件3 的表是按项目切的，但有两个坑
    1. 「3 转诊服务」和「4 信息推送」共用一张表（T4 里序号出现 3 和 4），
       按表序号当项目号会错位两格——必须读表里的序号列。
    2. 同一等级有多行（功能点 (1)(2)(3)…），等级列会重复出现同一个数字。
       要按 (序号, 等级) 聚合，不能一行当一条。
"""
from __future__ import annotations

import json
import os
import re
import sys

from docx import Document

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(BASE, "data", "std4s_src", "4s_2019.docx")
OUT_LIB = os.path.join(BASE, "rules", "standard_4s.json")
OUT_ITEMS = os.path.join(BASE, "rules", "standard_4s_items.json")

LEVELS = [0, 1, 2, 3, 4, 5]

# 「要点：」前面是项目名，后面是该项目的一句话目标
_POINT_SPLIT = re.compile(r"要点\s*[：:]")
_MARK = re.compile(r"^[（(]\s*(\d{1,2})\s*[)）]\s*")


def cell(tc) -> str:
    """单元格文本：段间用空串连接（原文里一句话常被折成多段）。"""
    return re.sub(r"\s+", " ", (tc.text or "").replace("\n", " ")).strip()


def parse_appendix1(doc) -> list[dict]:
    tb = doc.tables[0]
    rows = [[cell(c) for c in r.cells] for r in tb.rows]
    assert rows[0][0] == "序号", f"附件1 表头异常：{rows[0]}"
    out = []
    for r in rows[1:]:
        if not r[0].isdigit():
            continue
        out.append({
            "no": int(r[0]), "category": r[1], "project": r[2],
            "apply": r[3],
            # 应用评估两类：要求比例 → 按实际比例计分；只要求"有应用" → 0/100%
            "apply_type": "ratio" if "比例" in r[3] else "flag",
        })
    return out


def parse_appendix2(doc) -> list[dict]:
    tb = doc.tables[1]
    rows = [[cell(c) for c in r.cells] for r in tb.rows]
    assert rows[0][0] == "等级", f"附件2 表头异常：{rows[0]}"
    out = []
    for r in rows[1:]:
        m = re.match(r"(\d)\s*级", r[0])
        if not m:
            continue
        lv = int(m.group(1))
        # 选择项列形如「8/13」= 13 个选择项中至少 8 个达标；0 级是「——」
        sel_n = sel_need = None
        m2 = re.match(r"(\d+)\s*/\s*(\d+)", r[3])
        if m2:
            sel_need, sel_n = int(m2.group(1)), int(m2.group(2))
        basic = int(r[2]) if r[2].isdigit() else None
        score = int(r[4]) if r[4].isdigit() else None
        out.append({"level": lv, "content": r[1], "basic_need": basic,
                    "option_need": sel_need, "option_total": sel_n,
                    "min_score": score})
    return out


def parse_appendix3(doc) -> tuple[list[dict], dict]:
    """返回 (items, 自校验信息)。items 为「项目 × 等级」一条，points 为同级多行功能点。"""
    items: list[dict] = []
    for ti, tb in enumerate(doc.tables[2:], start=2):
        rows = [[cell(c) for c in r.cells] for r in tb.rows]
        # 项目 16（安全管理）3 级的第 (4) 个功能点是**垂直合并单元格**：
        # 等级列与基本项列在续行是空的。python-docx 对 vMerge 续行返回空串，
        # 不前向填充就会丢行（实测丢掉「医师在院外使用患者信息须进行审批管理」）。
        last_lv: int | None = None
        last_basic: str = ""
        last_no: int | None = None
        for r in rows[1:]:
            if not r[0].isdigit():
                continue
            no = int(r[0])
            if r[3]:
                m = re.match(r"(\d)", r[3])
                if m:
                    last_lv = int(m.group(1))
            if r[4]:
                last_basic = r[4]
            if last_lv is None:
                print(f"  ! T{ti} 序号 {no} 等级列无法解析且无可继承值：{r[3]!r}", file=sys.stderr)
                continue
            lv = last_lv
            proj_field = r[2]
            parts = _POINT_SPLIT.split(proj_field, maxsplit=1)
            name = parts[0].strip()
            goal = parts[1].strip() if len(parts) > 1 else ""
            body = r[5].strip()
            items.append({
                "no": no, "category": r[1], "project": name, "goal": goal,
                "level": lv, "basic": last_basic.strip() == "是",
                "text": body, "table": ti,
            })

    # 聚合：同 (no, level) 的多行合成一条，功能点按 (n) 标记切开
    merged: dict[tuple[int, int], dict] = {}
    for it in items:
        key = (it["no"], it["level"])
        cur = merged.get(key)
        if cur is None:
            cur = merged[key] = {
                "no": it["no"], "category": it["category"], "project": it["project"],
                "goal": it["goal"], "level": it["level"], "basic": it["basic"],
                "points": [], "raw": [],
            }
        # 基本项标注在同级内应当一致；不一致时以「是」为准并记进 anomalies
        if it["basic"] and not cur["basic"]:
            cur["basic"] = True
        cur["raw"].append(it["text"])
        for pt in _split_points(it["text"]):
            if pt not in cur["points"]:
                cur["points"].append(pt)

    out = sorted(merged.values(), key=lambda x: (x["no"], x["level"]))
    for it in out:
        it["raw"] = " ".join(it["raw"])
    return out, {}


def _split_points(text: str) -> list[str]:
    """一条评价格里可能写多个功能点（（1）…（2）…），也可能只有一句。"""
    t = (text or "").strip()
    if not t:
        return []
    marks = list(_MARK.finditer(t))
    if len(marks) >= 2:
        out = []
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(t)
            seg = t[m.end():end].strip(" ；;。")
            if len(seg) >= 3:
                out.append(seg)
        return out or [t.strip(" ；;。")]
    single = _MARK.sub("", t).strip(" ；;。")
    return [single] if len(single) >= 3 else []


def verify(items: list[dict], levels: list[dict], projects: list[dict]) -> dict:
    """用附件2 的「各级基本项数」校验附件3 的 basic 标注是否自洽。

    这是唯一一处能硬核对的地方：附件2 说 4 级有 9 个基本项，
    附件3 里 4 级标「是」的就该正好 9 个。对不上说明解析错位。
    """
    rep = {"by_level": {}, "mismatch": []}
    n_proj = len(projects)
    for lv in levels:
        L = lv["level"]
        basics = [it for it in items if it["level"] == L and it["basic"]]
        got = len(basics)
        want = lv.get("basic_need")
        opts = n_proj - got
        rep["by_level"][L] = {"basic": got, "option": opts,
                              "basic_need": want, "option_total": lv.get("option_total")}
        if want is not None and got != want:
            rep["mismatch"].append(f"{L} 级基本项 {got} 项，附件2 要求 {want} 项")
        if lv.get("option_total") is not None and opts != lv["option_total"]:
            rep["mismatch"].append(f"{L} 级选择项 {opts} 项，附件2 记为 {lv['option_total']} 项")
    # 每个项目至少要有 1 级内容，且等级不跳空
    missing = [p["no"] for p in projects
               if not [it for it in items if it["no"] == p["no"]]]
    if missing:
        rep["mismatch"].append(f"项目缺内容：{missing}")
    gaps = []
    for p in projects:
        lvs = sorted({it["level"] for it in items if it["no"] == p["no"]})
        want = [1, 2, 3, 4, 5]
        if [x for x in want if x not in lvs]:
            gaps.append(f"{p['no']} {p['project']} 缺 {'/'.join(str(x) for x in want if x not in lvs)} 级")
    rep["gaps"] = gaps
    return rep


def main():
    if not os.path.exists(SRC):
        sys.exit(f"找不到原件：{SRC}")
    doc = Document(SRC)
    projects = parse_appendix1(doc)
    levels = parse_appendix2(doc)
    items, _ = parse_appendix3(doc)
    rep = verify(items, levels, projects)

    print(f"附件1 项目 {len(projects)} 个 / 附件2 等级 {len(levels)} 条 / 附件3 条目 {len(items)} 条")
    for lv, v in rep["by_level"].items():
        print(f"  {lv} 级：基本 {v['basic']}（附件2 {v['basic_need']}）"
              f" 选择 {v['option']}（附件2 记 {v['option_total']}）")
    if rep["mismatch"]:
        print("  ! 校验不一致：", rep["mismatch"])
    if rep.get("gaps"):
        print("  ! 等级缺档：", rep["gaps"])
    pts_total = sum(len(it["points"]) for it in items)
    print(f"功能点合计 {pts_total} 条（平均每条目 {pts_total / max(1, len(items)):.1f}）")

    # 项目清单带上「首级/末级」与两级基本项标注，供报告与前端快速展示
    for p in projects:
        mine = [it for it in items if it["no"] == p["no"]]
        p["levels"] = [it["level"] for it in mine]
        p["points_total"] = sum(len(it["points"]) for it in mine)
        p["basic_at"] = {str(it["level"]): it["basic"] for it in mine}

    lib = {
        "name": "医院智慧服务分级评估标准体系（试行）",
        "short": "智慧服务分级评估",
        "alias": "4S",
        "doc_no": "国卫办医函〔2019〕236号",
        "issued": "2019-03-06",
        "source": "国家卫生健康委官网原件（docx，含附件1—3 表格）",
        "source_url": "https://www.nhc.gov.cn/yzygj/c100068/201903/004a87a8eb3f48c48ffb120dab883c4f/files/1732873349492_13398.docx",
        "levels": "0-5级",
        "target": "应用信息系统提供智慧服务的二级及以上医院",
        "scope_note": "电子病历、医院运营、教学、科研等信息化建设情况不在本评估范围内",
        "categories": [
            {"name": "诊前服务", "projects": [p["no"] for p in projects if p["category"] == "诊前服务"]},
            {"name": "诊中服务", "projects": [p["no"] for p in projects if p["category"] == "诊中服务"]},
            {"name": "诊后服务", "projects": [p["no"] for p in projects if p["category"] == "诊后服务"]},
            {"name": "全程服务", "projects": [p["no"] for p in projects if p["category"] == "全程服务"]},
            {"name": "基础与安全", "projects": [p["no"] for p in projects if p["category"] == "基础与安全"]},
        ],
        "projects": [{"no": p["no"], "category": p["category"], "project": p["project"],
                      "apply": p["apply"], "apply_type": p["apply_type"],
                      "levels": p["levels"], "points_total": p["points_total"]}
                     for p in projects],
        "level_requirements": levels,
        "method": {
            "local_score": "单个项目综合评分 = 功能评分 × 有效应用范围评分；各项目相加为局部应用总评分",
            "function_score": "功能评估按实现的功能等级获得等级评分；评为某一级别必须达到前几级相应的要求（累计口径）",
            "apply_score": ("要求「有应用」的项目：实际应用记 100%，未应用记 0；"
                            "要求比例的项目：实际比例即得分，精确到小数点后两位"),
            "apply_threshold": "比例项目：基本项实际应用不低于 80%，选择项不低于 50%",
            "overall": "整体分级 = 总分达最低总分 + 相应等级基本项全部达标 + 选择项至少 50% 达标",
            "semantics": ("附件3 说明：评估内容描述为「包括」的，其后所列功能须全部实现；"
                          "描述为「如」的，至少实现 1 项"),
        },
        "notes": [
            "「治疗」指对患者的非手术治疗（换药、透析、物理治疗、放射治疗、不计入手术的介入治疗等）",
            "基本项/选择项按**申报目标级**认定：同一项目在不同等级的归属可能不同",
        ],
        "counts": {
            "projects": len(projects), "levels": 6, "items": len(items),
            "points": pts_total,
            "by_level": {str(v["level"]): {"basic": rep["by_level"][v["level"]]["basic"],
                                           "option": rep["by_level"][v["level"]]["option"]}
                         for v in levels},
        },
        "verify": rep,
        "generated_by": "tools/parse_std4s_docx.py",
    }
    mat = {
        "source": "医院智慧服务分级评估标准体系（试行）附件3 官方 docx",
        "doc_no": "国卫办医函〔2019〕236号",
        "extractor": "python-docx 直读表格（非 OCR）",
        "items": [{k: it[k] for k in ("no", "category", "project", "goal", "level",
                                      "basic", "points", "raw")} for it in items],
        "counts": lib["counts"],
        "note": "附件3 原文；points 为按（n）标记切分的功能点，raw 为该级全部原文",
    }

    with open(OUT_LIB, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False, indent=1)
    with open(OUT_ITEMS, "w", encoding="utf-8") as f:
        json.dump(mat, f, ensure_ascii=False, indent=1)
    print(f"写出 {OUT_LIB}\n写出 {OUT_ITEMS}")
    if rep["mismatch"]:
        sys.exit("校验未通过，请先修解析（见上）")


if __name__ == "__main__":
    main()
