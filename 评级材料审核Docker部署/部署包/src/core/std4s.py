# -*- coding: utf-8 -*-
"""《医院智慧服务分级评估标准体系（试行）》（4S）加载与要求构造。

来源：国卫办医函〔2019〕236 号，2019-03-06 印发。规则包由
`tools/parse_std4s_docx.py` 从官网 **docx 原件**直接解析生成（不是 OCR）：
    rules/standard_4s.json        5 类别 / 17 业务项目 / 附件2 达标门槛 / 评分方法
    rules/standard_4s_items.json  17 项目 × 0—5 级 / 87 条条目 / 191 个功能点

⚠️ 与 2025 版最大的口径差异：**累计**
    2025 版附表是「每个项目、每一级一条主要评价内容」，四级就只看四级那一条；
    4S 原文（四、评估方法·（1）功能评分）明确写「评为某一级别必须达到前几级相应的
    要求」——所以申报 4 级时，该项目 1、2、3 级的功能要求同样要被核到。
    本模块的 `target_requirements(level)` 直接给**累计后**的要求，
    下游（规则层 / AI-2 / 报告）拿到的就是「这一级总共要交什么」，不必各自再累加。

⚠️ 基本项/选择项按**目标级**认定
    同一项目在不同等级的归属会变（如「诊疗预约」1—4 级是基本项、5 级是选择项）。
    附件2 给的数字可硬校验：1 级基本 4 项、2 级 6、3 级 8、4 级 9、5 级 9，
    解析结果与之一致（见 standard_4s.json 的 verify 字段）——这是本模块的自检点。

⚠️ 关键词匹配率同样**不作结论**
    4S 的功能点写得比 2025 具体（「支持患者在院外进行预约挂号，预约方式如：网站、
    手机APP、区域挂号平台等」），材料多半会照抄，命中率比 2025 高；但医院照样会
    改写（写成「微信、APP、自助机三渠道预约」）。所以 ratio 只用于**排序与定位**
    （先看哪些项目最不像有材料），缺失判定交给 AI-2 与人工。
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PATH = os.path.join(BASE, "rules", "standard_4s.json")
ITEMS_PATH = os.path.join(BASE, "rules", "standard_4s_items.json")

_CACHE: dict = {}

_CJK = re.compile(r"[\u4e00-\u9fff]")
_MARK = re.compile(r"[（(]\s*\d{1,2}\s*[)）]")


def load(path: Optional[str] = None) -> dict:
    path = path or DEFAULT_PATH
    if path in _CACHE:
        return _CACHE[path]
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    _CACHE[path] = data
    return data


def load_items(path: Optional[str] = None) -> dict:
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


def items(mat: dict) -> list[dict]:
    return (mat or {}).get("items") or []


def projects(lib: dict) -> list[dict]:
    return (lib or {}).get("projects") or []


def project(lib: dict, no: int) -> dict:
    return next((p for p in projects(lib) if p.get("no") == no), {})


def level_quota(lib: dict, level: int) -> dict:
    """附件2 该级的门槛：基本项数、选择项达标数、最低总分。"""
    for lv in (lib or {}).get("level_requirements") or []:
        if int(lv.get("level", -1)) == int(level):
            return lv
    return {}


def items_at(mat: dict, level: int) -> list[dict]:
    """该级条目（不含累计）。0 级是「医院没有…」的描述，不参与核验。"""
    return [it for it in items(mat) if int(it.get("level", -1)) == int(level)]


def cumulative(mat: dict, level: int) -> list[dict]:
    """1..level 的条目（累计口径）。"""
    return [it for it in items(mat) if 1 <= int(it.get("level", 0)) <= int(level)]


def target_requirements(lib: dict, mat: dict, level: int) -> list[dict]:
    """目标级要交的完整要求：17 个项目各一条，功能点已按 1..level 累计。

    返回项字段：
        no / category / project / apply / apply_type / basic（该级归属）
        points          [{"level": n, "text": ...}]  累计功能点，带来源级别
        levels          [1..level] 中该项目实际有要求的级
        new_at_level    本级新增功能点（相对 level-1），报告里高亮用
    """
    by_no: dict[int, list[dict]] = {}
    for it in cumulative(mat, level):
        by_no.setdefault(int(it["no"]), []).append(it)
    out = []
    for p in projects(lib):
        no = int(p["no"])
        its = sorted(by_no.get(no) or [], key=lambda x: int(x["level"]))
        at = next((x for x in its if int(x["level"]) == int(level)), None)
        pts, new_pts = [], []
        for it in its:
            lv = int(it["level"])
            for t in it.get("points") or []:
                pts.append({"level": lv, "text": t})
                if lv == int(level):
                    new_pts.append(t)
        out.append({
            "no": no, "category": p.get("category", ""), "project": p.get("project", ""),
            "apply": p.get("apply", ""), "apply_type": p.get("apply_type", "flag"),
            "goal": (at or {}).get("goal") or (its[0].get("goal") if its else ""),
            # 归属按目标级判：没有目标级条目时沿用最高一级的标注
            "basic": bool((at or its[-1] if its else {}).get("basic")),
            "points": pts, "new_at_level": new_pts,
            "levels": sorted({int(x["level"]) for x in its}),
            "has_level": at is not None,
        })
    return out


def quota_stats(lib: dict, mat: dict, level: int) -> dict:
    """按目标级统计基本项 / 选择项数量，并与附件2 核对。"""
    reqs = target_requirements(lib, mat, level)
    basic = [r for r in reqs if r["basic"]]
    option = [r for r in reqs if not r["basic"]]
    q = level_quota(lib, level)
    return {
        "level": level,
        "basic": [{"no": r["no"], "project": r["project"]} for r in basic],
        "option": [{"no": r["no"], "project": r["project"]} for r in option],
        "basic_count": len(basic), "option_count": len(option),
        "basic_need": q.get("basic_need"), "option_need": q.get("option_need"),
        "option_total": q.get("option_total"), "min_score": q.get("min_score"),
        "content": q.get("content", ""),
        "score_full": len(reqs) * int(level),   # 17 项目 × 目标级 = 功能分上限
        "match_quota": (q.get("basic_need") in (None, len(basic))
                        and q.get("option_total") in (None, len(option))),
    }


def split_points(text: str, limit: int = 14) -> list[str]:
    """把一段要求切成功能点（AI-2 用；4S 的 points 已切好，这里是兜底）。"""
    t = (_MARK.sub("｜", text or "")).strip()
    if not t:
        return []
    parts = [p.strip(" ；;。，,｜") for p in re.split(r"[｜；;。]", t)]
    parts = [p for p in parts if len(p) >= 4]
    return parts[:limit]


# ---------------------------------------------------------------- 项目章节与佐证核验
# 试过沿 2025 版那套「逐条功能点算 4 字指纹命中率」，在 4S 上**没有区分力**：
# 材料一个项目通常只有 4~6 句话，而项目累计要求 8~21 条功能点，逐条平均必然很低；
# 实测连几乎照抄标准原文的一句（「采用国产加密算法」）4 字命中率也只有 0.27，
# 17 个项目全落在 0.28~0.50 的窄带里，谁都不像——这套指标在这里只会制造噪声
# （第一次跑就因此把 17 个项目全报成「找不到对应表述」）。
#
# 4S 的评分公式是「功能评分 × 有效应用范围评分」，所以按标准自己的口径查：
#   ① 这个项目的章节在不在（缺整节 = 材料缺项）
#   ② 有没有给出有效应用范围佐证（比例数值 /「有应用」说明）
#   ③ 比例是否达到门槛（基本项 80%、选择项 50%）——材料自己写的数，可以直接判
#   ④ 有没有界面截图（没截图，功能无从佐证）
#   ⑤ 比例有没有统计区间（没区间，比例不可复核）
# 这五条都能指到材料里具体的一句，可复核、可整改。

_PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*[%％]")
_PERIOD = re.compile(r"20\d{2}\s*[年\-./]\s*\d{1,2}\s*[月\-./]?")
_TOC = re.compile(r"[….·]{2,}|第\s*\d+\s*页")
_LEAD = re.compile(r"^[0-9一二三四五六七八九十]{1,3}\s*[、.\-－—）)]{0,2}\s*")

# ---------------------------------------------------------------- 「有应用」类佐证
# 4S 的应用范围有两类口径：
#   ratio（要求比例）——按实际比例计分，必须给出数字，没有就按「比例待补」提示；
#   flag（「具备…并有应用」）——原文只说「有应用」，**没要求写「有应用」这三个字**。
# 判据是「这段说明能不能说明系统确实在用」，而不是字面匹配标准措辞。
# 踩过的坑：材料写「2026 年 8—10 月共接收院前预警 186 例」「日均推送 3,400 条」
# 「月均使用 21,600 次」——比「已上线」硬得多的实数，只因没有口头语被判「未说明实际应用」。
# 造成的后果更严重：项目 4「信息推送」是 4 级基本项，误判后 S1/S2 合并成一句
# 「基本项要求全部达标，材料层面即已不可能通过」——实际它有截图、有应用量，只是没写那三个字。
#
# 只排除了两样东西：① 只有统计区间（「2026 年 8—10 月」没有量，不算应用佐证）；
# ② 「计划/筹备/试运行/拟于」句（在部署不算应用）。
_PLAN_WORDS = ("计划", "拟于", "筹备", "将要", "尚未上线", "试运行中", "正在建设")
_APPLY_STRONG = ("已上线", "上线运行", "已运行", "投入使用", "实际应用", "有实际",
                 "在应用", "已应用", "在用", "已覆盖", "已开通", "已启用", "已部署",
                 "正式运行", "已建成", "目前使用")
# 用量类证据：数字 + 量词（186 例 / 3,400 条 / 21,600 次 / 1,260 单），
# 或「月均/日均/累计」这类频次词（后面必须还有一个数字，在 _usage_hits 里把）
_USAGE = re.compile(
    r"\d[\d,]*(?:\.\d+)?\s*(?:余)?\s*"
    r"(?:例|人次|条|单|次|件|台|张|份|笔|万个|万次|万条|万例|千人|千次)"
    r"|月均|日均|年均|累计|使用量|使用次数|调用量|访问量")
_USAGE_WORD = ("月均", "日均", "年均", "累计", "合计", "共", "使用量", "使用次数",
               "调用", "访问量", "受理", "办理", "接诊", "推送", "发送")
_APPLY_LABEL = re.compile(r"(有效)?应用(范围)?(情况)?\s*(说明|佐证|证明)\s*[：:]")
_NO_APPLY = re.compile(r"(暂未|尚未|未|没有|尚未开展|不涉及)\s*应用|本院(尚)?未(开展|上线)")

_PERIOD_ONLY = re.compile(r"^[\s\d年月日\-—./至到（）()共个]+$")


def _apply_line(text: str) -> str:
    """取「有效应用范围说明：」这一段（材料通常单独成句），取不到就用全文。"""
    t = text or ""
    m = _APPLY_LABEL.search(t)
    if not m:
        # 也接受「应用情况：」「使用情况：」「应用范围：」这类写法
        m = re.search(r"(应用情况|使用情况|应用范围)\s*[：:]", t)
    if not m:
        return t
    rest = t[m.end():]
    return (re.split(r"[。；;\n]", rest)[0] or t)[:220]


def _usage_hits(line: str) -> list[str]:
    """这一句里能证明「系统确实在用」的证据片段。"""
    line = line or ""
    hits: list[str] = []
    for m in _USAGE.finditer(line):
        s = m.group(0).strip()
        if _PERIOD_ONLY.match(s):          # 「8—10 月」这类区间没有量，不算
            continue
        if s and s not in hits:
            hits.append(s)
    if not hits:
        for m in re.finditer(r"(月均|日均|年均|累计|共|合计|接诊|受理|推送)[^。；;，,]{0,14}", line):
            s = m.group(0).strip()
            if re.search(r"\d", s):
                hits.append(s)
    return hits[:4]


def apply_evidence(text: str, apply_type: str) -> dict:
    """判「有效应用范围」是否给了佐证 —— flag 类项目专用（ratio 类看数字）。

    返回 {"ok", "kind", "quote", "why"}：
      kind = strong（已上线/已运行/已投入使用…）| usage（接收 186 例、日均 3,400 条）
      kind = none → ok=False，报告写成「未说明系统是否有实际应用」
    原文只要求「并有应用」，所以用量、覆盖范围、上线表述**任一条成立即可**，
    不再要求材料出现「有应用」这三个字。
    """
    line = _apply_line(text)
    if not line:
        return {"ok": False, "kind": "none", "quote": "",
                "why": "该章节没有「有效应用范围」说明"}
    if _NO_APPLY.search(line):
        return {"ok": False, "kind": "none", "quote": line[:80],
                "why": "材料自述未应用"}

    # ① 明确的上线/在用表述
    for w in _APPLY_STRONG:
        if w in line:
            return {"ok": True, "kind": "strong", "quote": line[:120],
                    "why": f"已有「{w}」类表述"}
    # ② 用量/覆盖面：数字 + 量词，或 月均/日均/累计 + 数字
    hits = _usage_hits(line)
    if hits:
        return {"ok": True, "kind": "usage", "quote": line[:120],
                "why": "已给出应用量：" + "、".join(hits)}
    # ③ 只有系统名/功能描述，没有任何使用痕迹
    if any(w in line for w in _PLAN_WORDS):
        return {"ok": False, "kind": "plan", "quote": line[:80],
                "why": "只写了建设/计划，未说明已应用"}
    if is_period_only(line):
        return {"ok": False, "kind": "none", "quote": line[:80],
                "why": "只写了统计区间，没有应用量"}
    # ④ 材料对这一段压根没写「应用」相关内容（如安全管理只谈了加密）——
    #   那是 S2 该报的「缺应用佐证」，不能在这个字段里说成「未说明是否投入应用」
    if not _APPLY_LABEL.search(text or ""):
        return {"ok": False, "kind": "none", "quote": "",
                "why": "未见「有效应用范围」说明"}
    return {"ok": False, "kind": "none", "quote": line[:80],
            "why": "有应用范围说明，但未给出应用量或上线表述"}


def is_period_only(sent: str) -> bool:
    """整句只有统计区间（没有量、没有系统名），不能算应用佐证。"""
    s = re.sub(r"20\d{2}\s*[年\-./]", "", sent or "")
    s = re.sub(r"\d{1,2}\s*[月\-./—至到~～]", "", s)
    s = re.sub(r"[\s\d、，,。；;：:—\-~～至到]", "", s)
    return len(s) <= 2




def _title_hit(line_text: str, name: str) -> bool:
    """这一行是不是某项目的标题行。

    必须严：「正文里提到项目名」不能当章节起点（「详见诊疗预约部分」会把章节切碎），
    目录行也不能（「1 诊疗预约………第 3 页」）。判据：行短、项目名在行首
    （允许前置 1 / 一、/ 1. 这类编号）、且不是目录行。
    """
    t = re.sub(r"\s+", "", line_text or "")
    if not name or len(t) > 22 or name not in t:
        return False
    if _TOC.search(t):
        return False
    return _LEAD.sub("", t).startswith(name)


def project_sections(lib: dict, docs: list) -> dict:
    """把材料按项目标题切成章节：{项目号: {pages, text, imgs}}。

    整册只有目录、正文没写该项目时这里不会有锚点——这正是「材料缺项」要抓的，
    所以 presence 也基于它，而不是全文子串匹配（目录里列了、正文没写，
    全文匹配会误判成"有材料"）。
    """
    projs = [p for p in projects(lib) if p.get("project")]
    anchors: list[dict] = []
    for di, d in enumerate(docs):
        for p in d.pages:
            for ln in p.lines:
                for pr in projs:
                    if _title_hit(ln.text, pr["project"]):
                        anchors.append({"di": di, "page": p.index, "y": ln.y0,
                                        "no": int(pr["no"]), "name": pr["project"]})
                        break

    out: dict = {}
    for i, a in enumerate(anchors):
        if a["no"] in out:          # 同一项目多次出现（正文后又附页）只取首次
            continue
        nxt = anchors[i + 1] if i + 1 < len(anchors) else None
        d = docs[a["di"]]
        texts, pages, imgs = [], [], 0
        for p in d.pages:
            if p.index < a["page"]:
                continue
            if nxt and nxt["di"] == a["di"] and p.index > nxt["page"]:
                break
            lo = a["y"] if p.index == a["page"] else 0.0
            hi = (nxt["y"] if (nxt and nxt["di"] == a["di"] and p.index == nxt["page"])
                  else 10 ** 6)
            for ln in p.lines:
                if lo <= ln.y0 < hi:
                    texts.append(ln.text)
            imgs += sum(1 for im in p.images if lo <= im.y0 < hi)
            pages.append(p.index)
        out[a["no"]] = {"pages": pages, "text": "".join(texts), "imgs": imgs}
    return out


def _sentences(text: str) -> list:
    return [s for s in re.split(r"[。；;\n]", text or "") if s.strip()]


def analyze(lib: dict, level: int, docs: list) -> dict:
    """逐项目核验「有效应用范围佐证」，给出可整改的检查项。

    返回 {"rows": [...], "sections": {...}, "items_total", "present"}
    rows 每项的 checks 取值为：missing_section / no_ratio / low_ratio /
    no_apply / no_period / no_shot（可同时多项）。
    """
    mat = load_items()
    reqs = target_requirements(lib, mat, level)
    secs = project_sections(lib, docs)
    rows = []
    for r in reqs:
        sec = secs.get(int(r["no"]))
        base = {"no": r["no"], "project": r["project"], "category": r["category"],
                "basic": r["basic"], "apply": r["apply"], "apply_type": r["apply_type"]}
        if not sec:
            rows.append({**base, "present": False, "pages": [], "imgs": 0,
                         "pcts": [], "pct_best": None,
                         "threshold": 80 if r["basic"] else 50,
                         "has_period": False, "has_apply": False,
                         "checks": ["missing_section"], "check_text": "整节未见",
                         "quote": ""})
            continue

        text = sec["text"]
        pcts, quotes = [], {}
        for sent in _sentences(text):
            # 只认与应用范围同句的百分比：别处的「满意度 98%」（如界面上的评分）
            # 不是应用比例，混进来会把不达标的项目算成达标
            if not any(w in sent for w in ("占", "比例", "率")):
                continue
            for m in _PCT.finditer(sent):
                v = float(m.group(1))
                if 0 < v <= 100:
                    pcts.append(v)
                    quotes.setdefault(v, sent.strip()[:80])
        thr = 80 if r["basic"] else 50
        best = max(pcts) if pcts else None
        has_period = bool(_PERIOD.search(text))
        # 「有应用」类项目：不再只认字面「有应用」，按实证判（见 apply_evidence）。
        # ⚠️ 比例类项目不走这条路：它的佐证就是比例，「有 255,973 人次」不能代替
        #   「占百分之几」——按标准，缺比例这一项就是 0 分，所以 has_apply 留 False，
        #   否则报告端会写出「已应用（用量佐证）」这种自相矛盾的结论。
        ae = apply_evidence(text, r["apply_type"])
        has_apply = ea_ok = bool(ae["ok"])
        if r["apply_type"] == "ratio":
            ea_ok = False

        checks = []
        if r["apply_type"] == "ratio":
            if best is None:
                checks.append("no_ratio")
                # 有实际用量但没给比例：不是「完全没佐证」，单独标出来，
                # 报告里按提示级出（S2b），不跟着 S2 一起判高风险
                if ae["ok"]:
                    checks.append("apply_ok")
            elif best < thr:
                checks.append("low_ratio")
        elif not ea_ok:
            # 只有「系统名 + 规划/区间」才算真缺佐证；给了用量/上线表述就通过
            checks.append("no_apply")
        if pcts and not has_period:
            checks.append("no_period")
        if not sec["imgs"]:
            checks.append("no_shot")

        if "low_ratio" in checks:
            check_text = f"{best:g}% < {thr}%"
        elif best is not None:
            check_text = f"{best:g}%"
        elif r["apply_type"] == "ratio" and ae["ok"]:
            check_text = "有用量无比例"
        elif ea_ok:
            check_text = "已应用" if ae["kind"] == "strong" else "已应用（用量佐证）"
        else:
            check_text = "未给出"

        rows.append({**base, "present": True, "pages": sec["pages"],
                     "imgs": sec["imgs"], "pcts": pcts, "pct_best": best,
                     "threshold": thr, "has_period": has_period,
                     "has_apply": has_apply, "apply_kind": ae["kind"],
                     "apply_why": ae["why"], "apply_quote": ae["quote"],
                     "checks": checks,
                     "check_text": check_text,
                     "quote": quotes.get(best, "") or (ae["quote"] if ae["kind"] == "usage" else "")})

    return {"level": level, "rows": rows, "sections": secs,
            "items_total": len(rows),
            "present": sum(1 for x in rows if x["present"])}


def project_presence(lib: dict, docs: list) -> dict:
    """材料里真正**成节**出现的项目（目录列了但正文没写，不算有）。"""
    secs = project_sections(lib, docs)
    found = sorted(secs)
    missing = [{"no": p["no"], "project": p["project"], "category": p.get("category", "")}
               for p in projects(lib) if int(p["no"]) not in secs]
    total = len(projects(lib))
    return {"found": found, "missing": missing,
            "organized": len(found) >= 5, "total": total,
            "ratio": round(len(found) / max(1, total), 3)}



def coverage(lib: dict, level: int, docs: list, scope: str = "both") -> dict:
    """给 engine 的统一覆盖度结构，`mode="4s"`。

    刻意**不**填 2018 口径的 basic_covered / option_covered：那两个字段表达的是
    「基本项是否全部达标、选择项达标数够不够」，4S 里这件事要靠「项目功能等级 +
    应用比例」算，程序给不出（也不该猜）。填 0 会被读成「一个都没做」，
    所以下游 rule_e_clause_lib 见到 mode=4s 直接让行，判定交给 rule_s_std4s。
    """
    if not lib:
        return {}
    mat = load_items()
    an = analyze(lib, level, docs)
    rows = an["rows"]
    q = quota_stats(lib, mat, level)
    return {
        "mode": "4s", "level": level,
        "version": lib.get("name", ""), "doc_no": lib.get("doc_no", ""),
        "issued": lib.get("issued", ""), "scope": scope or "both",
        "gates_total": len(rows),
        "gates_missing": sum(1 for r in rows if not r["present"]),
        "projects_total": len(projects(lib)),
        "projects_found": len(an.get("sections") or {}),
        "missing_projects": [r["project"] for r in rows if not r["present"]],
        "basic_total": q.get("basic_count", 0),
        "basic_list": [b["project"] for b in (q.get("basic") or [])],
        "option_total": q.get("option_count", 0),
        "min_score": q.get("min_score"),
        "basic_covered": 0, "option_covered": 0, "need_option": 0,
        "missing_basic": [], "roles": {},
    }


def version_label(lib: dict) -> str:
    if not lib:
        return ""
    return f"{lib.get('name','')}（{lib.get('doc_no','')}，{lib.get('issued','')} 印发）"
