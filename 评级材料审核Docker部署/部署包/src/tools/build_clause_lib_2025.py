# -*- coding: utf-8 -*-
"""把官方《智慧医疗分级评价方法及标准（2025版）》的指标矩阵导入为逐项赋分明细。

背景
----
2025 版的 752 项指标矩阵**未公开发布**，系统默认只能做「条文门槛核验」
（rules/standard_2025.json）。拿到官方附件（或院内从分级评价平台导出的明细）后，
用本脚本导入，即可在核验结论里附上逐项赋分依据。

期望的表结构（xlsx 首个工作表 / csv / tsv；表头可含同义词）
----------------------------------------------------------
    角色 | 项目 | 级别 | 指标内容 | 分值 | 功能类型
    病房医师 | 病房医嘱处理 | 5 | 支持医嘱套餐下达…… | 5 | 关键功能

· 分值为 5 / 3 / 1，分别对应 关键功能 / 推荐功能 / 可选功能
· 级别为 1—8 的整数
· 角色、项目缺失时回退到标准包里的 12 角色 / 38 项目清单

自校验
------
导入前会核对三个总数：角色 12 个、业务项目 38 项、指标 752 项。
对不上就**报错不落库**（--allow-mismatch 可强制写入，并记录差异原因）。

用法
----
    python tools/build_clause_lib_2025.py --src 附件.xlsx
    python tools/build_clause_lib_2025.py --src 附件.xlsx --check     # 只校验不写
    python tools/build_clause_lib_2025.py --src 附件.xlsx --allow-mismatch
"""
from __future__ import annotations

import csv
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STD_JSON = os.path.join(BASE, "rules", "standard_2025.json")
OUT_JSON = os.path.join(BASE, "rules", "standard_2025_items.json")

HEADER_ALIASES = {
    "role": ["角色", "工作角色", "业务角色"],
    "project": ["项目", "业务项目", "评价项目", "项目名称"],
    "level": ["级别", "等级", "适用级别", "评价级别"],
    "content": ["指标内容", "指标", "评价内容", "功能要求", "指标描述", "内容"],
    "score": ["分值", "分数", "赋分", "权重"],
    "kind": ["功能类型", "类型", "功能属性", "属性"],
}
EXPECT_ROLES, EXPECT_PROJECTS, EXPECT_ITEMS = 12, 38, 752
SCORE_KIND = {5: "关键功能", 3: "推荐功能", 1: "可选功能"}


def _pick(row: dict, key: str) -> str:
    for alias in HEADER_ALIASES[key]:
        for k, v in row.items():
            if alias and alias in str(k) and v not in (None, ""):
                return str(v).strip()
    return ""


def read_rows(path: str) -> list[dict]:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm", ".xls"):
        try:
            from openpyxl import load_workbook
        except ImportError:
            sys.exit("缺少 openpyxl：pip install openpyxl")
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        data = list(ws.iter_rows(values_only=True))
        if not data:
            return []
        header = [str(c).strip() if c is not None else "" for c in data[0]]
        rows = []
        for r in data[1:]:
            if not r or all(c in (None, "") for c in r):
                continue
            rows.append({header[i] if i < len(header) else f"col{i}": v
                         for i, v in enumerate(r)})
        return rows
    if ext in (".csv", ".tsv", ".txt"):
        with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
            sample = f.read(4096)
            f.seek(0)
            delim = "\t" if (ext in (".tsv", ".txt") or sample.count("\t") > sample.count(",")) else ","
            return [dict(r) for r in csv.DictReader(f, delimiter=delim)]
    sys.exit(f"不支持的格式：{ext}（支持 xlsx / csv / tsv / txt）")


def normalize(rows: list[dict]) -> tuple[list[dict], dict]:
    items, problems = [], []
    for r in rows:
        content = _pick(r, "content")
        if not content:
            continue
        raw_level = _pick(r, "level")
        raw_score = _pick(r, "score")
        try:
            level = int(float(str(raw_level).strip("级 　")))
        except Exception:
            level = 0
        try:
            score = int(float(str(raw_score).strip("分 ")))
        except Exception:
            score = 0
        if not (1 <= level <= 8):
            problems.append(f"级别非法：{raw_level!r} / {content[:20]}")
        if score not in SCORE_KIND:
            problems.append(f"分值非法：{raw_score!r} / {content[:20]}")
        items.append({
            "role": _pick(r, "role"), "project": _pick(r, "project"),
            "level": level, "content": content[:400],
            "score": score if score in SCORE_KIND else 0,
            "kind": _pick(r, "kind") or SCORE_KIND.get(score, ""),
        })
    return items, {"problems": problems[:40], "problem_count": len(problems)}


def summarize(items: list[dict], std: dict) -> dict:
    roles = {i["role"] for i in items if i["role"]}
    projects = {i["project"] for i in items if i["project"]}
    per_level = {}
    for i in items:
        per_level[str(i["level"])] = per_level.get(str(i["level"]), 0) + 1
    per_role_score = {}
    for i in items:
        key = i["role"] or "未标角色"
        per_role_score.setdefault(key, {"total": 0, "max": 0})
        per_role_score[key]["total"] += i["score"]
    return {
        "items": len(items),
        "roles": len(roles),
        "projects": len(projects),
        "per_level": dict(sorted(per_level.items())),
        "per_role_score": per_role_score,
        "expected": {"items": EXPECT_ITEMS, "roles": EXPECT_ROLES, "projects": EXPECT_PROJECTS},
        "std_roles": len(std.get("roles") or []),
        "std_projects": len(std.get("projects") or []),
        "indicators_declared": (std.get("metrics") or {}).get("indicators"),
    }


def main():
    args = sys.argv[1:]
    if not args or "--src" not in args:
        print(__doc__)
        sys.exit(1)
    src = args[args.index("--src") + 1]
    check_only = "--check" in args
    allow = "--allow-mismatch" in args
    if not os.path.exists(src):
        sys.exit(f"文件不存在：{src}")

    with open(STD_JSON, "r", encoding="utf-8") as f:
        std = json.load(f)

    items, probs = normalize(read_rows(src))
    summary = summarize(items, std)
    print(f"读取 {os.path.basename(src)}")
    print(f"  指标 {summary['items']} 项（官方声明 {summary['indicators_declared']}）")
    print(f"  角色 {summary['roles']} 个（期望 {EXPECT_ROLES}）")
    print(f"  项目 {summary['projects']} 项（期望 {EXPECT_PROJECTS}）")
    print(f"  各级分布 {summary['per_level']}")
    if probs["problem_count"]:
        print(f"  ⚠ 字段异常 {probs['problem_count']} 处，示例：")
        for p in probs["problems"][:5]:
            print("    -", p)

    mism = []
    if summary["items"] != EXPECT_ITEMS:
        mism.append(f"指标数 {summary['items']} ≠ {EXPECT_ITEMS}")
    if summary["roles"] and summary["roles"] != EXPECT_ROLES:
        mism.append(f"角色数 {summary['roles']} ≠ {EXPECT_ROLES}")
    if summary["projects"] and summary["projects"] != EXPECT_PROJECTS:
        mism.append(f"项目数 {summary['projects']} ≠ {EXPECT_PROJECTS}")

    if mism:
        print("✗ 自校验未通过：" + "；".join(mism))
        if not allow:
            print("  未写入。确认附件本身无误后可用 --allow-mismatch 强制写入。")
            sys.exit(2)
        print("  --allow-mismatch 已生效，继续写入并记录差异。")
    if check_only:
        print("✓ 仅校验模式，未写文件。")
        return

    payload = {
        "source": os.path.basename(src),
        "standard": std.get("name"),
        "doc_no": std.get("doc_no"),
        "summary": summary,
        "mismatch": mism,
        "items": items,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f"✓ 已写入 {OUT_JSON}")
    print("  系统下次审核会自动带上逐项赋分依据（见报告「2025版门槛核验」页说明）。")


if __name__ == "__main__":
    main()
