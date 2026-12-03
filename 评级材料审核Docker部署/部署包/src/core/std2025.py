# -*- coding: utf-8 -*-
"""2025 版《智慧医疗分级评价方法及标准》加载与条文门槛核验。

⚠️ 定位说明（重要）
    官方全文与 752 项指标矩阵**未在公网公开发布**（以国卫医资源便函〔2025〕13 号
    征求意见函形式下发各省，正式版经分级评价平台下发）。因此这里做的是
    「**条文门槛核验**」：把标准里明文写出、且带级别归属的要求，逐条检查实证材料
    中是否有对应证据；**不是**复现官方赋分（5/3/1 分累计）——那需要未公开的指标矩阵。

核验口径
    · 每个门槛带 from_level：目标级别 >= from_level 才适用（如 OFD 4 级起、北斗+国密 5 级起）
    · 命中判据是关键词级证据（材料里有没有这句话/这个界面），不是功能实现与否的证明，
      所以结论一律用「材料中未见…证据」表述，避免把"没写"当成"没做"
    · 闭环场景按已公开的清单逐项判缺失数，22 项中未公开的部分不臆造
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PATH = os.path.join(BASE, "rules", "standard_2025.json")
ITEMS_PATH = os.path.join(BASE, "rules", "standard_2025_items.json")

_CACHE: dict = {}

# 类别 → 缺失时的默认严重度（门槛自带 severity 优先）
CATEGORY_ORDER = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9"]


def load(path: Optional[str] = None) -> dict:
    path = path or DEFAULT_PATH
    if path in _CACHE:
        return _CACHE[path]
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    data["_version"] = data.get("name") or "智慧医疗分级评价方法及标准（2025版）"
    _CACHE[path] = data
    return data


def load_items(path: Optional[str] = None) -> dict:
    """官方逐项赋分明细（可选）。

    由 tools/build_clause_lib_2025.py 导入生成；不存在时返回 {}，
    系统退化为纯条文门槛核验。
    """
    p = path or ITEMS_PATH
    if p in _CACHE:
        return _CACHE[p]
    data: dict = {}
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    _CACHE[p] = data
    return data


def gates_for(lib: dict, level: int) -> list[dict]:
    """目标级别适用的门槛（from_level <= level <= to_level）。"""
    out = []
    for g in lib.get("gates") or []:
        lo = int(g.get("from_level") or 1)
        hi = int(g.get("to_level") or 8)
        if lo <= level <= hi:
            out.append(g)
    return out


def _rx(keys: list[str]):
    parts = [re.escape(k) for k in keys if k]
    if not parts:
        return None
    return re.compile("|".join(parts), re.IGNORECASE)


class Index:
    """在材料中定位关键词证据，结果缓存（同一关键词组只扫一遍）。"""

    def __init__(self, docs: list):
        self.docs = docs or []
        self._cache: dict = {}

    def find(self, keys: list[str]):
        key = tuple(keys)
        if key in self._cache:
            return self._cache[key]
        got = None
        rx = _rx(keys)
        if rx is not None:
            for d in self.docs:
                for p in d.pages:
                    if not rx.search(p.mflat):
                        continue
                    for ln in p.lines:
                        if rx.search(ln.text) or rx.search("".join(ln.text.split())):
                            got = (d, p, ln)
                            break
                    if got is None:
                        got = (d, p, None)   # 整页命中但落在跨行处
                    break
                if got:
                    break
        self._cache[key] = got
        return got


def _unit(gid: str, title: str, quote: str, advice: str, severity: str,
          matched, missing_dims: Optional[list] = None, dims: Optional[list] = None) -> dict:
    return {
        "id": gid, "title": title, "quote": quote, "advice": advice,
        "severity": severity, "matched": bool(matched), "hit": matched if matched else None,
        "dims": dims or [], "missing_dims": missing_dims or [],
    }


def evaluate(lib: dict, level: int, docs: list) -> dict:
    """按类别汇总门槛核验结果。

    返回 {category: {"label","units","total","missing",
                    "missing_titles","missing_dims","severity","worst_hit"}}
    """
    if not lib:
        return {}
    idx = Index(docs)
    out: dict[str, dict] = {}

    def bucket(cat: str) -> dict:
        if cat not in out:
            out[cat] = {"label": (lib.get("category_labels") or {}).get(cat, cat),
                        "units": [], "total": 0, "missing": 0,
                        "missing_titles": [], "missing_dims": [], "severity": "info"}
        return out[cat]

    # ---- S2 闭环管理：用已公开清单逐项判（医嘱闭环5级，其余6级）
    loops = [x for x in (lib.get("closed_loops") or {}).get("items", [])
             if int(x.get("level") or 5) <= level]
    if loops:
        b = bucket("S2")
        for lp in loops:
            hit = idx.find(lp.get("any") or [])
            u = _unit(f"LOOP:{lp['name']}", f"{lp['name']}（{lp['level']}级）",
                      "对22个闭环场景进行了明确要求……其中医嘱执行闭环为5级，其余均为6级",
                      "每个闭环需给出监控环节定义、全流程状态展示与时序记录，能追溯每一环节的责任人与时间。",
                      "warn", hit)
            b["units"].append(u)
            b["total"] += 1
            if not u["matched"]:
                b["missing"] += 1
                b["missing_titles"].append(lp["name"])
                b["severity"] = "warn"

    # ---- 其余类别：按门槛逐条判
    for g in gates_for(lib, level):
        cat = g.get("category") or "S5"
        b = bucket(cat)
        sev = g.get("severity") or "info"
        if g.get("dims"):
            dims = list(g["dims"])
            miss = []
            first_hit = None
            dim_any = g.get("dim_any") or {}
            for dim in dims:
                keys = dim_any.get(dim) or [dim]
                hit = idx.find(keys)
                if hit is None:
                    miss.append(dim)
                elif first_hit is None:
                    first_hit = hit
            u = _unit(g["id"], g["title"], g.get("quote", ""), g.get("advice", ""),
                      sev, first_hit, missing_dims=miss, dims=dims)
        else:
            hit = idx.find(g.get("any") or [])
            u = _unit(g["id"], g["title"], g.get("quote", ""), g.get("advice", ""),
                      sev, hit)
        b["units"].append(u)
        b["total"] += 1
        if not u["matched"]:
            b["missing"] += 1
            b["missing_titles"].append(g["title"])
            for dim in u["missing_dims"]:
                b["missing_dims"].append(f"{g['title']}·{dim}")
            # 同类里最重的级别作为该条结论的严重度
            if sev == "warn":
                b["severity"] = "warn"
    return {k: out[k] for k in CATEGORY_ORDER if k in out}


def coverage(lib: dict, level: int, docs: list, scope: str = "both") -> dict:
    """2025 口径的覆盖度：不做基本项/选择项，改出门槛覆盖 + 业务项目出现数。"""
    if not lib:
        return {}
    ev = evaluate(lib, level, docs)
    total = sum(v["total"] for v in ev.values())
    miss = sum(v["missing"] for v in ev.values())
    flat = "".join(p.flat for d in docs for p in d.pages)
    projects = lib.get("projects") or []
    found = [n for n in projects if n and (n in flat or _bigram(n, flat))]
    return {
        "mode": "gate",
        "level": level,
        "version": lib.get("_version") or lib.get("name", ""),
        "doc_no": lib.get("doc_no", ""),
        "scope": scope or "both",
        "gates_total": total,
        "gates_missing": miss,
        "projects_total": len(projects),
        "projects_found": len(found),
        "missing_projects": [n for n in projects if n not in found],
        "categories": {k: {"label": v["label"], "total": v["total"],
                           "missing": v["missing"],
                           "missing_titles": v["missing_titles"][:8],
                           "severity": v["severity"]}
                       for k, v in ev.items()},
        # 兼容旧字段，避免下游读取报错
        "basic_total": 0, "basic_covered": 0, "missing_basic": [],
        "option_total": 0, "option_covered": 0, "need_option": 0, "roles": {},
    }


def _bigram(name: str, flat: str) -> bool:
    if len(name) < 3:
        return name in flat
    grams = [name[i:i + 2] for i in range(len(name) - 1)]
    hit = sum(1 for g in grams if g in flat)
    return hit / len(grams) >= 0.7


def version_label(lib: dict) -> str:
    """给报告/前端用的一行版本说明。"""
    if not lib:
        return ""
    return f"{lib.get('name','')}（{lib.get('doc_no','')}，{lib.get('issued','')} 印发）"


# ---------------------------------------------------------------- 指标矩阵核验
# 2025 版真正的评价内容是附表里 12 角色 × 38 业务项目 × 各级别的「主要评价内容」
# （由 tools/parse_std2025_table.py 从官方扫描件还原成 rules/standard_2025_items.json）。
# 这里做的是**逐条指标的证据核验**：把每条评价内容切成 4 字片段，看材料里能对上多少。

_SPLIT_RE = re.compile(r"[（(]\s*[0-9一二三四五六七八九十]+\s*[)）]|[；;。\n]")
_POINT_MARK = re.compile(r"[（(]\s*\d{1,2}\s*[)）]")


def split_points(text: str, limit: int = 14) -> list[str]:
    """把一条「主要评价内容」切成分功能点，供 AI 逐条判定。

    ⚠️ 必须由**程序**切、不能让模型自己切：同一个项目会送多个条款块给模型，
    模型每次切分的粒度不同，回来合并「哪条被覆盖」时就对不上号
    （实测同一条要求一次切成 7 条、一次切成 9 条，并集算出来是错的）。
    """
    t = (text or "").strip()
    if not t:
        return []
    parts = [p.strip("；;。，, ") for p in _POINT_MARK.split(t)]
    parts = [p for p in parts if len(p) >= 4]
    if len(parts) <= 1:
        parts = [p.strip() for p in re.split(r"[；;。]", t) if len(p.strip()) >= 4]
    return parts[:limit]


def matrix_items(mat: dict) -> list[dict]:
    if not mat:
        return []
    items = mat.get("items") or mat.get("rows") or []
    return items


def items_for_level(mat: dict, level: int) -> list[dict]:
    """目标级别及以下（cumulative）需要达标的指标。

    标准原文：评为某一级别必须达到前一级别相应的要求 ⇒ 目标级要累计 1..level。
    但 2025 版并非每级都有内容（有的项目从 2/3 级起、有的层级直接跳过），
    所以按「level <= 目标级」取，不做补齐。
    """
    return [it for it in matrix_items(mat) if 1 <= int(it.get("level", 0)) <= level]


def target_items(mat: dict, level: int) -> list[dict]:
    """目标级别**本级**的官方指标要求（报告「指标要求对照」直接消费）。"""
    return [dict(it) for it in matrix_items(mat)
            if int(it.get("level", 0)) == level]


def _grams(text: str, size: int = 4, limit: int = 48) -> list[str]:
    """取若干 4 字片段作为证据指纹（去标点、去序号）。"""
    t = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text or "")
    t = _SPLIT_RE.sub("", t)
    if len(t) <= size:
        return [t] if t else []
    seen, out = set(), []
    step = max(1, (len(t) - size) // limit)
    for i in range(0, len(t) - size + 1, step):
        g = t[i:i + size]
        if g not in seen:
            seen.add(g)
            out.append(g)
        if len(out) >= limit:
            break
    return out


def evaluate_matrix(mat: dict, level: int, docs: list,
                    covered: float = 0.34, partial: float = 0.15,
                    exact_level: bool = True) -> dict:
    """逐条核验指标证据，返回按角色汇总的结果。

    判定：材料里能对上 ≥34% 的指纹 → covered；≥15% → partial；否则 missing。
    这是**关键词级**核验，只能说明「材料里有没有对应表述」，
    不等于医院没做——所以下游一律表述为「未见证据」，且不计入评分。
    """
    # 默认**只取目标级**的指标：实证材料是按申报级别组织截图与说明的，
    # 拿 1 级的老要求（如"手工方式处理医嘱"）去比对五级材料，会清一色判"缺失"，
    # 实测累计口径下 5 级材料只有 7/175 命中，纯属口径错误而非材料问题。
    items = ([dict(it) for it in matrix_items(mat) if int(it.get("level", 0)) == level]
             if exact_level else [dict(it) for it in items_for_level(mat, level)])
    if not items:
        return {}
    flat = "".join(p.flat for d in docs for p in d.pages)
    flat_l = flat.lower()

    roles: dict[str, dict] = {}
    for it in items:
        key = f"{it.get('role_no','')}|{it.get('role','')}"
        r = roles.setdefault(key, {"role": it.get("role", ""), "role_no": it.get("role_no", ""),
                                   "total": 0, "covered": 0, "partial": 0, "missing": 0,
                                   "miss": []})
        grams = _grams(it.get("content", ""))
        hit = sum(1 for g in grams if g in flat or g.lower() in flat_l)
        ratio = hit / len(grams) if grams else 0.0
        verdict = ("covered" if ratio >= covered
                   else "partial" if ratio >= partial else "missing")
        r["total"] += 1
        r[verdict] += 1
        it["_ratio"] = round(ratio, 3)
        it["_verdict"] = verdict
        if verdict == "missing":
            r["miss"].append(it)

    allmiss = [it for it in items if it.get("_verdict") == "missing"]
    return {
        "level": level,
        # 带上逐条匹配率（下游按 code 合并进报告/Excel，别在这里丢掉）
        "items": items,
        "items_total": len(items),
        "covered": sum(r["covered"] for r in roles.values()),
        "partial": sum(r["partial"] for r in roles.values()),
        "missing": len(allmiss),
        "roles": roles,
        "worst": sorted(allmiss, key=lambda x: x.get("_ratio", 0))[:30],
        "matrix_counts": (mat.get("counts") or {}),
    }
