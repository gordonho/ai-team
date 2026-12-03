# -*- coding: utf-8 -*-
"""条款库：按目标级别算出「必须有的项目」，再比对材料里实际出现了哪些。

判定逻辑（对应《分级评价标准》的整体应用水平评价方法）：
  · 基本项：目标级别下标注为基本项的项目，必须全部有材料，且有效应用≥80%
  · 选择项：目标级别下非基本项的项目，(基本项+选择项) 达标数不得低于附表2 的要求
    （例如 4 级：16 个基本项 + 至少 10 个选择项达标）
"""
from __future__ import annotations

import json
import os
from typing import Optional

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_LIB = os.path.join(BASE, "rules", "clause_lib.json")

_CACHE: dict = {}


def load(path: Optional[str] = None) -> dict:
    path = path or DEFAULT_LIB
    if path in _CACHE:
        return _CACHE[path]
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    data["_names"] = {x["project_no"]: x["name"] for x in data.get("projects", [])}
    data["_roles"] = {x["project_no"]: x["role"] for x in data.get("projects", [])}
    _CACHE[path] = data
    return data


def requirement(lib: dict, level: int) -> dict:
    """目标级别下必须覆盖的项目集合。"""
    if not lib:
        return {}
    req = lib.get("required", {}).get(str(level)) or {}
    names = lib["_names"]
    basic = [(no, names.get(no, "")) for no in req.get("basic", [])]
    option = [(no, names.get(no, "")) for no in req.get("option", [])]
    lr = lib.get("level_req", {}).get(str(level), {})
    return {"basic": basic, "option": option,
            "need_option": lr.get("选择项需达标", 0),
            "min_total": lr.get("最低总分", 0),
            "basic_total": lr.get("基本项", 0),
            "option_total": lr.get("选择项总数", 0)}


def _bigram_hit(name: str, flat: str) -> bool:
    """容忍 OCR 一字之差：二元组命中率 ≥ 0.7 视为出现。"""
    if len(name) < 3:
        return False
    grams = [name[i:i + 2] for i in range(len(name) - 1)]
    if not grams:
        return False
    hit = sum(1 for g in grams if g in flat)
    return hit / len(grams) >= 0.7


SCOPE_BOTH = "both"      # 全量口径：基本项 + 选择项
SCOPE_OPTION = "option"  # 仅选择项口径：只评价选择项分册


def coverage(lib: dict, level: int, docs: list, scope: str = SCOPE_BOTH) -> dict:
    """比对材料覆盖率。返回缺失基本项、已覆盖选择项计数等。

    scope="option" 时，基本项照常算覆盖率（供参考），但不作为缺件结论——
    只提供了选择项分册的材料，按选择项标准评价才有意义。
    """
    req = requirement(lib, level)
    if not req:
        return {}
    flat = "".join(p.flat for d in docs for p in d.pages)
    # 标题/目录里的项目名也算出现，但要在正文里才算有材料，故分两档提示
    covered_basic, missing_basic = [], []
    covered_option, missing_option = [], []
    for no, name in req["basic"]:
        (covered_basic if (name in flat or _bigram_hit(name, flat)) else missing_basic).append((no, name))
    for no, name in req["option"]:
        (covered_option if (name in flat or _bigram_hit(name, flat)) else missing_option).append((no, name))
    return {
        "level": level,
        "version": lib.get("version", ""),
        "scope": scope or SCOPE_BOTH,
        "basic_total": len(req["basic"]),
        "basic_covered": len(covered_basic),
        "missing_basic": missing_basic,
        "option_total": len(req["option"]),
        "option_covered": len(covered_option),
        "need_option": req["need_option"],
        "missing_option": missing_option[:20],
        "roles": lib.get("_roles", {}),
    }


def coverage_from_rows(rows: list, docs: list, level: int = 0,
                       scope: str = SCOPE_BOTH) -> dict:
    """用户自带条款表（条款号/条款名称/分册/级别/必查）时的覆盖率。"""
    flat = "".join(p.flat for d in docs for p in d.pages)
    basic, option = [], []
    for r in rows:
        name = (r.get("name") or r.get("clause") or "").strip()
        if not name:
            continue
        vol = r.get("volume", "") or ""
        required = (r.get("required", "是") or "是") != "否"
        bucket = basic if ("基本" in vol or (not vol and required)) else option
        bucket.append((r.get("clause", ""), name))
    covered_b = [x for x in basic if x[1] in flat or _bigram_hit(x[1], flat)]
    covered_o = [x for x in option if x[1] in flat or _bigram_hit(x[1], flat)]
    return {
        "level": level, "version": "自定义条款表", "scope": scope or SCOPE_BOTH,
        "basic_total": len(basic), "basic_covered": len(covered_b),
        "missing_basic": [x for x in basic if x not in covered_b],
        "option_total": len(option), "option_covered": len(covered_o),
        "need_option": 0, "missing_option": [x for x in option if x not in covered_o][:20],
        "roles": {},
    }
