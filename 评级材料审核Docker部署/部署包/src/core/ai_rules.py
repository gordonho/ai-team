# -*- coding: utf-8 -*-
"""AI 语义审核层：本地大模型只做「规则判不准」的那几件事。

分工原则（这是整套系统的边界，不能含糊）：

  规则层（core/rules.py）  ── 可枚举、可复现、结果确定 ── 决定评分与等级
        ↓ 判不了的四类语义题
  AI 层（本文件）          ── 需理解语义、有不确定性 ── 只出「提示」，不进评分

为什么 AI 不进评分：
  · 同一份材料两次审核可能得到不同结论，报告就失去了作为整改依据的效力；
  · 专家评审时你说「AI 认为不合格」没有说服力，说「第 37 页说明只写了已实现」
    才有。所以 AI 的每条结论都必须落到**原文摘录 + 页码**，由人复核定性。

四条 AI 规则（都是关键词永远做不对的）：
  AI-1 说明敷衍     ：说明是不是只复述界面标题、抄了一遍截图上的字
  AI-2 功能点未覆盖 ：标准要求的功能点，材料是否真有证据（而非只出现了条款号）
  AI-3 疑似纸质搬家 ：是不是把纸质病历扫描/拍照后塞进系统
  AI-4 危急值缺环   ：报告→接收→处置→记录，缺哪个环节
"""
from __future__ import annotations

import difflib
import json
import os
import re

from .models import Evidence, Finding, INFO, WARN
from . import clauselib
from . import std2025
from . import std4s
from . import rules as R

SYS = (
    "你是中国电子病历系统应用水平分级评价的资深评审专家，"
    "常年审核医院提交的实证材料，特别擅长识别「凑材料」式的敷衍说明和"
    "「纸质病历搬进系统」式的伪电子化。"
    "你的判断必须严格基于给定原文，不得推测未出现的内容。"
    "你只输出一个 JSON 对象，不输出任何解释性文字。"
)

ADVICE_NOTE = "（此条由本地大模型判定，仅供参考，需人工复核定性）"


# ---------------------------------------------------------------- 辅助

def _ev(doc, page, snippet: str = "", note: str = "") -> Evidence:
    return Evidence(doc=doc.name, page=page.index if page else 0,
                    bbox=None, snippet=(snippet or "")[:160], note=note)


def _clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", "", s or "")
    return s[:n]


def _hit4s_title(line: str, lib: dict):
    """智慧服务材料的标题行 → (项目号, 项目名)。

    4S 材料不写「3.1 病房医嘱处理」这种条款号，标题就是「1 诊疗预约」，
    与电子病历的 CLAUSE_HEAD_RE 完全不同。不单独认，一份合格的 4S 材料会
    切出 0 个单元 —— 实测 AI 层直接空转（units=0 calls=0），
    报告上却是「AI 已启用」，等于悄悄少掉了语义判定。
    """
    if not lib or not line:
        return None
    for p in std4s.projects(lib):
        name = p.get("project") or ""
        if name and std4s._title_hit(line, name):
            return int(p["no"]), name
    return None


# 图片标题（图注）：`01.01.3 1-1 …`、`图01.01.3 2-17 …`、`01.02.5（1）-1.1 …`、`图3-1 …`。
# 这类文字是**截图的标题**，不是申报人写的实现说明。实测它常被当成说明送进 AI-1，
# 模型看到「图 1-1 患者主索引界面」就判「说明只复述界面标题」——误报的来源。
_CAPTION_RE = re.compile(
    r"^\s*(?:图|表)?\s*\d{2}\s*[.．]\s*\d{2}\s*[.．]\s*\d\s*"
    r"(?:[（(]\s*\d+\s*[)）])?\s*\d*\s*[\-－—–]\s*\d+(?:\s*[.．]\s*\d+)?"
    r"|^\s*(?:图|表)\s*\d+\s*[\-－—–]\s*\d+"
)
# 申报人写的实现说明的起头。只认这几个标签，避免把正文里的「实现」二字当标签。
_EXPLAIN_RE = re.compile(
    r"(具体实现方式|具体实现方法|具体实现说明|具体做法"
    r"|实现方式说明|实现方法说明|实现情况说明|实现说明"
    r"|实现方式[:：]|实现方法[:：])")
# 「截图说明：图 1-1 为预约挂号界面」这类是**图注的行文版**，仍属图片标题，不是实现说明。
_SHOT_NOTE_RE = re.compile(r"^\s*(?:截图说明|图片说明|图示说明|图注)\s*[:：]")
_PAGE_NO_RE = re.compile(
    r"^\s*(?:第\s*[\dIVXivxⅠⅡⅢⅣⅤ]+\s*页|[-—–]\s*\d+\s*[-—–]|\d{1,4})\s*$")


def _running_heads(doc) -> tuple[set, set]:
    """找出每页重复出现的页眉/页脚行。

    这些行（医院名 + 材料名、页码）会被拼进说明文字，模型据此以为「说明里有系统名」。
    判据用**跨页重复**而不是固定坐标：材料横竖版混排，坐标不可靠。
    """
    from collections import Counter
    n = len(doc.pages)
    top: Counter = Counter()
    bot: Counter = Counter()
    for p in doc.pages:
        h = p.height or 1.0
        for ln in p.lines:
            t = (ln.text or "").strip()
            if len(t) < 2:
                continue
            if ln.y1 <= h * 0.12:
                top[t] += 1
            elif ln.y0 >= h * 0.86:
                bot[t] += 1
    need = max(3, int(n * 0.2))
    if n < 5:
        return set(), set()
    return ({t for t, c in top.items() if c >= need},
            {t for t, c in bot.items() if c >= need})


def _in_image(p, ln) -> bool:
    """行坐标落在页面图像块内 → 是截图里的字（OCR），不是申报人写的说明。"""
    for im in p.images:
        if (im.x0 - 3 <= ln.x0 and ln.x1 <= im.x1 + 3
                and im.y0 - 3 <= ln.y0 and ln.y1 <= im.y1 + 3):
            return True
    return False


def _build_units(ctx, std4s_lib: dict = None) -> list[dict]:
    """一个「审核单元」= 一个条款（标题 + 申报人写的说明 + 图注 + 截图上的字）。

    必须按**行**切，不能按页切：一份材料常把 3.1 和 3.2 排在同一页，
    按页切会让 3.1 的说明里混进 3.2 的内容，模型据此判「说明切题」必然判错。
    （这是实测踩到的：3.1 单元拿到 192 字，实际 3.1 只有 96 字。）

    三类文字必须分开存，混在一起就是误报源头（实测踩过）：
      · text：申报人写的「具体实现方式」段 —— **只有它能用来判「说明是否敷衍」**；
      · caps：截图图注（`01.01.3 1-1 …`）—— 只是图片标题，写的是这张图拍的是什么；
      · ocr ：截图界面上的字（含混合页里落在图像块内的行）。
    交付物里报告的「说明原文」只能取自 text，不能取自 caps。
    """
    units: list[dict] = []
    for d in ctx["docs"]:
        heads, foots = _running_heads(d)
        cur = None
        for p in d.pages:
            for ln in p.lines:
                t = (ln.text or "").strip()
                code = title = None
                if std4s_lib and t and not R._is_toc_page(p):
                    hit = _hit4s_title(t, std4s_lib)
                    if hit:
                        code, title = f"{hit[0]:02d}", hit[1]
                if code is None:
                    m = R.CLAUSE_HEAD_RE.match(t) if t else None
                    if m:
                        c = m.group(1).replace("．", ".")
                        rest = t[m.end(1):m.end(1) + 1]
                        if (len(c) >= 3 and rest not in ("-", "~", "～", "—", "–")
                                and not ("第" in t and "页" in t) and len(t) <= 46
                                and len(re.findall(r"[\u4e00-\u9fa5]", m.group(2))) >= 2
                                and not R._is_toc_page(p)):
                            code, title = c, m.group(2).strip()
                if code:
                    if cur and (cur["text"] or cur["ocr"] or cur["caps"]):
                        units.append(cur)
                    cur = {"doc": d, "code": code, "title": title, "pages": [p],
                           "text": "", "ocr": "", "caps": [], "imgs": 0,
                           "start_page": p.index}
                    continue
                if cur is None:
                    continue
                if p.index not in [x.index for x in cur["pages"]]:
                    cur["pages"].append(p)
                if not t:
                    continue
                # 页眉/页脚（医院名+材料名、页码）：拼进说明只会让模型误以为有系统名
                if t in heads or t in foots:
                    continue
                if _PAGE_NO_RE.match(t) and (ln.y1 <= p.height * 0.12
                                             or ln.y0 >= p.height * 0.86):
                    continue
                # 图片标题 = 图注，归 caps，绝不能进「说明文字」
                if _CAPTION_RE.match(t) or _SHOT_NOTE_RE.match(t):
                    cur["caps"].append(t)
                    continue
                # 落在图像块内的行 = 截图里的字（混合页的 OCR 行也在这里），归 ocr
                if p.source == "ocr" or _in_image(p, ln):
                    cur["ocr"] += t
                else:
                    cur["text"] += t
        if cur and (cur["text"] or cur["ocr"] or cur["caps"]):
            units.append(cur)

    for u in units:
        u["imgs"] = sum(len(p.images) for p in u["pages"])
        # 注意：不能在这里先剥「实现方式说明：」标签——剥了以后 _EXPLAIN_RE 就找不到
        # 说明段的起点了（实测 4S 材料全被判成「无说明」，AI-1 直接空转）。标签在切完再剥。
        raw = u["text"].strip()
        # 只保留「具体实现方式/方法」及其后续：前面的表头、标准要求原文、子项标题
        # 都不是申报人的说明。逐字保留原文，确保报告里的摘录能被人复核。
        m = _EXPLAIN_RE.search(raw)
        u["has_explain"] = bool(m)
        body = raw[m.start():] if m else ""
        # 「实证截图：」是图区的分隔标签，不是说明内容（其后的图注已单独归 caps）
        body = body.split("实证截图")[0].strip()
        # 去掉开头的标签（「具体实现方式：」「实现方式说明：」），标签本身不是说明
        body = re.sub(r"^(?:具体实现方式|具体实现方法|具体实现说明|具体做法"
                      r"|实现方式说明|实现方法说明|实现情况说明|实现说明"
                      r"|实现方式|实现方法)\s*[:：]?", "", body).strip()
        u["text"] = body
        u["caps"] = "；".join(dict.fromkeys(u["caps"]))[:800]
        u["ocr"] = u["ocr"][:3000]
    return units


def _alias_map(cfg: dict, projects: list, old_projects: list = None) -> dict:
    """材料条款名 → 标准项目，手工映射表。

    现实里医院材料常用简称（「病房护理」「检验报告查阅」），与标准项目名
    （「护理记录」「病房报告浏览」）对不上。程序猜会猜错，错一次就是纯误报，
    所以留成配置项：ai.yaml 的 project_alias 里写一行就能对上。

    ⚠️ 右边的序号按**2018 版 39 个项目**编号（写的是老习惯，沿用不改），
    2025 模式下必须经 PROJ_2018_TO_2025 翻译——否则「9」会被当成 2025 的
    「处方书写」（2018 的 9 号是「护理记录」），把护理材料拿处方要求去判。
    """
    raw = (cfg or {}).get("project_alias") or {}
    by_no = {int(p["project_no"]): p for p in (old_projects or projects)
             if p.get("project_no")}
    by_name = {p.get("name"): p for p in projects}
    out = {}
    for k, v in raw.items():
        key = re.sub(r"[\s·、,，。:：]", "", str(k))
        proj = None
        if isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit()):
            p18 = by_no.get(int(v))
            if p18:
                proj = by_name.get(p18.get("name")) or _p2018_to_p2025(p18.get("name", ""), projects)
        else:
            proj = by_name.get(str(v))
        if key and proj:
            out[key] = proj
    return out


# ---------------------------------------------------------------- 项目解析
# 2018《电子病历系统应用水平分级评价标准（试行）》附录2 的 39 个项目名
# → 2025《智慧医疗分级评价方法及标准》的 38 个项目名。
#
# 为什么需要这张表：医院的实证材料是按**2018 版附录2 的项目与编号**组织的
# （2025 版 2025-01 才征求意见，材料早按老口径准备）。2025 版把「病房检验申请」
# 与「病房检查申请」合并成「病房检验检查申请」、「门诊检验/检查报告」合并成
# 「门急诊报告查阅」，编号体系整体重排（2018 的 01.04 是病房检查申请，
# 2025 的 01.04 却是病房病历记录）。所以**不能按编号平移**，只能按名称翻译。
#
# 值为 None 表示两版之间没有确定对应（2018「基础设施与安全管控」在 2025 拆成
# 电子病历安全的 3 个项目，「临床数据整合」拆进信息整合的 2 个）——
# 宁可不判，也不硬套到某个项目上，否则就是拿错要求去扣材料的分。
PROJ_2018_TO_2025 = {
    "病房医嘱处理": "病房医嘱处理",
    "病房检验申请": "病房检验检查申请",
    "病房检验报告": "病房报告浏览",
    "病房检查申请": "病房检验检查申请",
    "病房检查报告": "病房报告浏览",
    "病房病历记录": "病房病历记录",
    "病人管理与评估": "患者管理与评估",
    "医嘱执行": "医嘱执行",
    "护理记录": "护理记录",
    "处方书写": "处方书写",
    "门诊检验申请": "门急诊检验检查申请",
    "门诊检验报告": "门急诊报告查阅",
    "门诊检查申请": "门急诊检验检查申请",
    "门诊检查报告": "门急诊报告查阅",
    "门诊病历记录": "门急诊病历记录",
    "申请与预约": "预约管理",
    "检查记录": "检查记录",
    "检查报告": "检查报告",
    "检查图像": "检查图像",
    "标本处理": "标本处理",
    "检验结果记录": "检验结果记录",
    "报告生成": "报告生成",
    "一般治疗记录": "一般治疗记录",
    "手术预约与登记": "手术治疗记录",
    "麻醉信息": "麻醉记录",
    "监护数据": "监护数据",
    "血液准备": "血液管理",
    "配血与用血": "血液管理",
    "门诊药品调剂": "药事管理",
    "病房药品配置": "药事管理",
    "病历质量控制": "病历质量控制",
    "电子病历文档应用": "电子病历文档应用",
    "病历数据存储": "病历数据存储",
    "电子认证与签名": "电子认证与签名",
    "基础设施与安全管控": None,
    "系统灾难恢复体系": "业务连续性与灾难恢复体系",
    "临床数据整合": None,
    "医疗质量控制": "医疗质控",
    "知识获取及管理": "知识获取及管理",
}

# 材料条款标题里「（1）-1.2」「(3)_2.1」「1-1」这类子项前缀：这类标题是**子项描述**，
# 不是项目名，拿它去对项目名只会误配（实测核出过「检查报告」抢走整个「检查申请」组）
_SUBITEM_RE = re.compile(r"^\s*[（(]|^\s*\d+\s*[-_－]\s*\d+|[-_－]\s*\d+\.\d+")


def _is_project_title(t: str) -> bool:
    t = (t or "").strip()
    return bool(t) and len(t) <= 14 and not _SUBITEM_RE.search(t)


def _p2018_to_p2025(name: str, projects: list):
    target = PROJ_2018_TO_2025.get((name or "").strip())
    if not target:
        return None
    return next((p for p in projects if p.get("name") == target), None)


def resolve_projects(units: list, projects: list, alias: dict = None,
                     old_projects: list = None) -> tuple[list, list, dict]:
    """确定每个条款单元对应的**2025 项目**。

    三级策略，一级比一级宽松，但每一级都不会"猜"：
      ① 条款标题直接对 2025 项目名（`_match_project`，三重约束）
      ② 条款标题对 **2018 项目名**，再用 PROJ_2018_TO_2025 翻译成 2025 项目
      ③ **同编号组继承**：一个项目下的子项标题常只写「（1）-1.2 护士审核」，
         项目名只出现在段落标题行上。组内只要有一行能定项目，整组都归它。

    返回 (命中列表[(unit, proj)], 未命中标题列表, 组级解析结果{code: proj})。
    """
    old_projects = old_projects or []
    hits: dict[int, dict] = {}
    group: dict[str, list] = {}
    for i, u in enumerate(units):
        group.setdefault((u.get("code") or "")[:5], []).append((i, u, 0.0))
        p, sim = _match_project(u["title"], projects, alias)
        if p:
            hits[i] = {"proj": p, "how": "名称", "sim": sim}
            continue
        if old_projects and _is_project_title(u["title"]):
            op, osim = _match_project(u["title"], old_projects)
            if op:
                p2 = _p2018_to_p2025(op.get("name", ""), projects)
                if p2:
                    hits[i] = {"proj": p2, "how": "2018名称翻译", "sim": osim}

    # ③ 组级继承
    group_proj: dict[str, dict] = {}
    for code, members in group.items():
        if not code or len(code) < 5:
            continue
        best = None
        for i, u, _ in members:
            h = hits.get(i)
            if not h or not _is_project_title(u["title"]):
                continue
            if best is None or h["sim"] > best["sim"]:
                best = h
        if best:
            group_proj[code] = best
            for i, u, _ in members:
                if i not in hits:
                    hits[i] = {"proj": best["proj"], "how": "同组继承",
                               "sim": round(best["sim"], 2)}

    out, unmatched = [], []
    for i, u in enumerate(units):
        h = hits.get(i)
        if h:
            out.append((u, h["proj"]))
        else:
            unmatched.append(f"{u['code']} {u['title']}")
    return out, unmatched, group_proj


def _match_project(title: str, projects: list, alias: dict = None):
    """把材料里的条款标题对上标准里的项目名。

    这里必须保守：材料自己编的条款号（3.1）与标准项目代码（01.01）不是一套体系，
    只能按名称对。一旦对错，就会拿**别的条款**的功能点去要求材料，产生纯误报。
    （实测「病房护理」会被错配到「病房医嘱处理」，两者只共享"病房"二字。）

    因此加三重约束，任一不满足就放弃匹配（宁可不判）：
      1. 相似度 ≥ 0.75
      2. 有 3 字以上连续公共子串（"病房"这种 2 字前缀不算）
      3. 第一名与第二名的差距 ≥ 0.10（"病房检验报告" vs "门诊检验报告" 属歧义，
         材料标题看不出门诊还是病房，不能替它选）
    """
    t = re.sub(r"[（(].*?[)）]", "", title or "").strip()
    t = re.sub(r"[\s·、,，。:：]", "", t)
    if len(t) < 3:
        return None, 0.0
    if alias and t in alias:
        return alias[t], 1.0

    scored = []
    for p in projects:
        name = p.get("name") or ""
        if not name:
            continue
        s = difflib.SequenceMatcher(None, t, name).ratio()
        sub = difflib.SequenceMatcher(None, t, name).find_longest_match(0, len(t), 0, len(name))
        # 最长连续公共子串长度
        if name in t or t in name:
            s = max(s, 0.9)
        scored.append((s, sub.size, p, name))
    if not scored:
        return None, 0.0
    scored.sort(key=lambda x: (-x[0], -x[1]))
    top_s, top_sub, top_p, top_name = scored[0]
    second_s = scored[1][0] if len(scored) > 1 else 0.0

    if top_s < 0.75:
        return None, top_s
    if top_sub < 3 and top_s < 0.9:
        return None, top_s
    if top_s - second_s < 0.10:
        return None, top_s      # 歧义：材料标题不足以区分
    return top_p, top_s



# ---------------------------------------------------------------- 文字质量闸门
# 现实材料常见两种「文字不可用」：① 扫描件自带的劣质 OCR 文字层（实测某院五级分册
# 275/334 页是「扫描图 + 乱码文字层」，如「一人民医 - 全科享麟住吊生茫：哐〕前熙的器」）；
# ② 截图区域识别不出字。拿这种文字去判「说明是否敷衍」「功能点是否覆盖」，
# 结论只能是「通篇乱码/覆盖 0 个」——听起来像材料问题，其实是识别问题。
# 判据用**常用字命中率**（真实中文文本 ~0.75+，乱码多在 0.6 以下）：
_COMMON = set(
    "的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工"
    "也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小"
    "物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形"
    "相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建"
    "月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长"
    "求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战"
    "先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受"
    "联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议"
    "声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且"
    "究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支"
    "般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王"
    "按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严龙飞"
    "病历医嘱检验检查护理患者医师护士科室门诊住院费用诊断手术麻醉药品处方报告数据系统"
    "功能实现方式截图说明支持查询录入修改删除打印审核发送接收执行记录时间科室部门管理"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def text_quality(text: str) -> float:
    """常用字命中率。真实中文材料 ~0.75+；扫描件乱码层多在 0.6 以下。"""
    cs = _CJK_RE.findall(text or "")
    if len(cs) < 12:
        return 0.0
    return sum(1 for c in cs if c in _COMMON) / len(cs)


def _rollup(found: list, limit: int, note: str) -> list:
    """同类结论超过 limit 条时，保留前 limit 条、其余压成一条汇总。

    不这么做，一份扫描件材料能刷出 60 条「说明疑似敷衍」，把真正要紧的规则结论埋掉
    （实测报告首屏全是 AI-1，A4「无书签」这种必改项反而要滚动才看得到）。
    """
    if len(found) <= limit:
        return found
    head, rest = found[:limit], found[limit:]
    pages = [e.page for f in rest for e in f.evidence if e.page > 0][:6]
    roll = Finding(
        code=head[0].code, title=f"{head[0].title}（其余同类）", severity=INFO,
        message=f"另有 {len(rest)} 个条款块属于同类情况：{note}。明细见 Excel 清单，此处合并显示。",
        advice=head[0].advice,
        evidence=[Evidence(doc=head[0].evidence[0].doc if head[0].evidence else "",
                           page=pg, note="同类条款页") for pg in pages],
        count=len(rest), source="ai", confidence=0.5)
    return head + [roll]


# ---------------------------------------------------------------- AI-1 说明敷衍

def ai_explain_quality(units, client, cfg) -> list[Finding]:
    """说明是否实质解释了实现方式，还是只复述界面标题。

    ⚠️ 只拿「具体实现方式」段来判（units 的 text）。截图下方的**图片标题**（caps）
    是图注，不是申报人的说明——拿它判「只复述界面标题」必然误报（实测踩过）。
    没有说明段的条款块直接不判，计入 _ai1_no_note。
    """
    no_note = [u for u in units if not u.get("text")]
    if no_note:
        cfg["_ai1_no_note"] = len(no_note)
    # 硬闸门：文字明显是乱码的条款块直接不送模型（省调用，也避免"通篇乱码"式结论）
    cands = [u for u in units if len(u["text"]) >= 12 and text_quality(u["text"]) >= 0.55]
    skipped = len([u for u in units if len(u["text"]) >= 12]) - len(cands)
    if skipped:
        cfg["_ai1_skipped"] = skipped
    if not cands:
        return []

    def one(u):
        prompt = f"""【条款】{u['code']} {u['title']}

【申报人填写的说明文字】（申报材料里「具体实现方式」那一栏的原文）
{_clip(u['text'], 700) or '（无）'}

【截图下方的图片标题】（只是图注，说明这张图拍的是什么；**不是**申报人写的说明，
不得作为判断「说明是否敷衍」的依据，也不要摘它作证据）
{_clip(u.get('caps') or '', 300) or '（无）'}

【截图界面上识别出的文字】（OCR，可能有错字；只作参照，不能代替说明）
{_clip(u['ocr'], 500) or '（无）'}

任务：只判断【申报人填写的说明文字】是否实质解释了本条款如何通过信息系统实现。
先判对象再判质量：图片标题、截图里的界面字都**不是**说明文字。

判为敷衍（restate=true, score 0-2）的情形：
· 说明只是重复界面标题、菜单名，如「如图所示，系统已实现该功能」
· 说明只是把截图上的字原样抄一遍，没有补充任何截图之外的信息
· 说明只有「已实现」「已完成」「符合要求」等无信息量的话
· 说明只有政策口号、文件名称，没有系统层面的操作路径

判为实质（restate=false, score 3-5）的情形 —— 注意：**篇幅短不等于敷衍**：
· 写明具体操作路径（哪个模块→哪个菜单→做什么）
· 写明关键字段、校验规则、流转去向、接口对接方式
· 写明系统行为的具体细节（如"按药品字典校验剂量""扫码执行并回写执行时间"）

关键区分：只要出现了「具体系统名/模块 + 具体动作 + 数据去哪了」这三要素中的两个，
即使只有一句话，也应判为实质（score 3 分）。只有通篇没有任何具体信息才给 0-1 分。

若【申报人填写的说明文字】为空、只有图注或只有子项标题（即没有可判的说明），
返回 low_text=true，不要判敷衍。若【截图界面上识别出的文字】明显是 OCR 乱码，
也只作 low_text 处理。

evidence 必须从【申报人填写的说明文字】里逐字摘录；说明为空时 evidence 返回空字符串。

只输出 JSON：
{{"restate": true, "score": 0, "low_text": false, "reason": "不超过25字", "evidence": "说明中最能证明敷衍的一句原文，不超过30字"}}"""
        r = client.chat_json(prompt, SYS, max_tokens=300)
        if not r:
            return None
        return u, r

    results = client.map_concurrent(cands, one)
    out = []
    for item in results:
        if not item:
            continue
        u, r = item
        if r.get("low_text"):
            cfg["_ai1_low"] = int(cfg.get("_ai1_low") or 0) + 1
            continue
        try:
            score = float(r.get("score", 3))
        except (TypeError, ValueError):
            score = 3.0
        # 只在「高度敷衍」时报：score<=1 且模型明确判为复述。
        # 实测 score<=2 会把「护理文书结构化录入，生命体征自动写入体温单」
        # 这种有模块有动作的说明误判成复述，假阳性太伤可信度。
        if score > 1 or not r.get("restate"):
            continue
        ev = str(r.get("evidence") or "")[:60]
        # 分档：完全没信息（0-0.5 分）算高风险，信息不足（1 分）只做提示，
        # 否则 AI 层会满屏警告，反而把真正要紧的几条埋掉。
        # 文字质量偏低时即使模型判 0 分也只做提示：那是识别问题，不是材料问题
        sev = WARN if (score <= 0.5 and text_quality(u["text"]) >= 0.66) else INFO
        out.append(Finding(
            code="AI-1", title="说明疑似只复述界面标题", severity=sev,
            message=(f"{u['doc'].name} 第 {u['pages'][0].index} 页（条款 {u['code']} "
                     f"{u['title']}）：{r.get('reason') or '说明未体现系统实现方式'}"),
            advice=("三段式里的「实现方式说明」要写系统怎么做的（模块、字段、规则、流转），"
                    "不能只写「已实现」。专家看说明是为验证系统真实功能，抄标题会被判定材料不实。"
                    + ADVICE_NOTE),
            evidence=[_ev(u["doc"], u["pages"][0], snippet=ev, note="说明原文")] if ev else [],
            count=1, clause=u["code"], source="ai",
            confidence=round(1 - score / 5, 2)))
    out.sort(key=lambda f: (0 if f.severity == WARN else 1, f.confidence and -f.confidence))
    return _rollup(out, int(cfg.get("max_same_findings") or 10),
                   "说明只复述界面/无操作路径")


# ---------------------------------------------------------------- AI-2 功能点覆盖

def ai_clause_points(units, client, cfg, points_lib: dict, level: int,
                     projects: list) -> list[Finding]:
    """标准要求的每个功能点，材料里是否有证据支持。

    ⚠️ 粒度改过一次，别改回去
        第一版是「一个条款块 vs 整个项目的本级要求」逐块出结论。实测 10 条结论全是
        「标准要求 9 个功能点，材料仅体现 0 个」——因为一个条款块只是项目下
        **一张截图**（如「医生在医生站点击护理记录查看入院评估单」），
        当然不可能覆盖「护理记录」5 级要求的 9 个功能点。这不是材料问题，是口径错。

        现在按标准的真实口径做**项目级汇总**：同一项目下的所有条款块分别比对同一份
        要求，某个功能点只要**任一条款块**能证明就算覆盖；项目级仍有未覆盖的点才出结论，
        并列出已比对多少个条款块、哪些块涉及。这既符合专家评审的实际做法
        （一个项目的多张截图共同证明一个项目的功能），也把误报从"每块一条"降到"每项目一条"。
    """
    if not points_lib or not projects:
        return []
    # 智慧服务（4S）自有 17 个项目体系，与 2018 电子病历 39 项目没有可翻译的对应关系：
    # 传 old_projects 会让「诊疗预约」这类标题走 2018 名称翻译被错配，故置空。
    is_4s = bool(projects and projects[0].get("std") == "4s")
    old_projects = [] if is_4s else ((clauselib.load() or {}).get("projects") or [])
    alias = _alias_map(cfg, projects, old_projects)
    resolved, unmatched, _grp = resolve_projects(units, projects, alias, old_projects)
    cfg["_unmatched"] = unmatched

    cands = []
    for u, proj in resolved:
        pv = points_lib.get(str(proj["project_no"]), {}).get(str(level)) or {}
        content = (pv.get("content") or "").strip()
        # 规则包里已按（n）标记切好的功能点优先用（4S 与 2025 都给了 points）：
        # 让模型自己切，同一项目多次调用的粒度会不一致，回来合并「哪条被覆盖」就对不上号
        pts = list(pv.get("points") or []) or std2025.split_points(content)
        if not pts:
            continue
        cands.append((u, proj, pts))
    if not cands:
        return []

    def one(item):
        u, proj, pts = item
        numbered = "\n".join(f"{i}. {p}" for i, p in enumerate(pts, 1))
        # 4S 是累计口径（1—N 级要求一起核）且附件3 有「包括/如」的语义约定，
        # 不告诉模型这两点，它会把「前几级的功能点」当成本级要求判缺失。
        std_note = (f"（1—{level} 级**累计**要求，前几级功能同样要有证据）"
                    if is_4s else "")
        sem_rule = ("· 原文用「包括」的，其后所列功能须全部出现；用「如」的，出现其一即可\n"
                    if is_4s else "")
        prompt = f"""【标准要求】{level} 级 · {proj['name']}{std_note}
标准原文按功能点切分为下列 {len(pts)} 条：
{numbered}

【医院提交的这一个条款块】（说明文字 + 图片标题 + 截图识别文字）
条款：{u['code']} {u['title']}
【申报人说明（具体实现方式）】{_clip(u['text'], 500) or '（无）'}
【图片标题（图注，只是截图的名字，属间接线索）】{_clip(u.get('caps') or '', 300) or '（无）'}
【截图识别文字（OCR）】{_clip(u['ocr'], 500) or '（无）'}

任务：逐条判断本条款块能否证明第 n 条要求已经实现。
判据从严：
· 必须能从上述文字找到该功能存在的痕迹（界面文字、字段名、操作记录、状态流转）
· 仅仅出现条款标题、或出现同类词但语义不符，都不算覆盖
· 图片标题是图注，只能当线索；没有说明或截图文字佐证时，不能单凭图注判为覆盖
· 一个条款块通常只能证明少数几条，**不要把没看到的判成覆盖**
· OCR 文字含错字时按语义判断，不因错字否掉
{sem_rule}
若上述材料文字明显是 OCR 乱码（如「一人民医-全科享麟住吊生茫」）、无法据此判断，
不要硬判 covered=false，直接返回 low_text=true。
只输出 JSON：
{{"points": [{{"no": 1, "covered": true, "why": "不超过10字"}}], "low_text": false, "reason": "不超过25字"}}
points 必须覆盖全部 {len(pts)} 条，不能省略。"""
        # 功能点多的项目（4S 累计可达 21 条）按条数放宽，否则 JSON 被截断导致整块作废
        r = client.chat_json(prompt, SYS, max_tokens=max(700, min(2400, 80 + len(pts) * 26)))
        return (item, r) if r else None

    results = client.map_concurrent(cands, one)

    # 项目级汇总：同一 (项目, 级别) 的所有条款块取并集
    agg: dict[str, dict] = {}
    for item in results:
        if not item:
            continue
        (u, proj, pts), r = item
        key = str(proj["project_no"])
        a = agg.setdefault(key, {"proj": proj, "pts": pts, "covered": {},
                                 "units": [], "reasons": []})
        if r.get("low_text"):
            a.setdefault("low", []).append(u)
            continue
        a["units"].append(u)
        for p in (r.get("points") or []):
            if not isinstance(p, dict):
                continue
            try:
                no = int(p.get("no"))
            except (TypeError, ValueError):
                continue
            if 1 <= no <= len(pts) and p.get("covered"):
                a["covered"].setdefault(no, u)
        if r.get("reason"):
            a["reasons"].append(str(r["reason"])[:30])

    out = []
    for key, a in agg.items():
        total = len(a["pts"])
        got = len(a["covered"])
        if not a["units"] and a.get("low"):
            # 全部条款块文字都识别不清 → 不下"未覆盖"结论，只提示人工核对
            u0 = a["low"][0]
            out.append(Finding(
                code="AI-2", title="文字识别质量不足，功能点未判定", severity=INFO,
                message=(f"{a['proj']['project_no']} {a['proj']['name']}（{level} 级）："
                         f"本项目 {len(a['low'])} 个条款块的文字均是 OCR 乱码，"
                         f"无法据此判断标准要求的 {total} 个功能点是否覆盖，未作判定"),
                advice=("请提供可复制文字的界面截图或补充实现方式说明；"
                        "扫描件自带的乱码文字层不算有效证据。" + ADVICE_NOTE),
                evidence=[_ev(u0["doc"], u0["pages"][0], note="文字识别质量不足")],
                count=len(a["low"]), source="ai", confidence=0.3))
            continue
        if total < 2 or got >= total:
            continue
        ratio = got / total
        proj = a["proj"]
        # 4S 是累计口径：4 级要 161 个功能点，而一个条款块通常只讲一件业务
        # ⇒ 覆盖率天然很低，不能按 2018 的「一条一条对」去升级严重度。
        # 只有一条都没覆盖（等于这个条款块对标准要求毫无证明力）才提醒。
        if proj.get("std") == "4s" and got > 0:
            sev = INFO
        else:
            sev = WARN if ratio < 0.6 else INFO
        missing = [i for i in range(1, total + 1) if i not in a["covered"]]
        nums = "、".join(str(i) for i in missing[:8]) + ("…" if len(missing) > 8 else "")
        lack = "；".join(a["pts"][i - 1][:46] for i in missing[:3])
        tail = ("（4S 为累计口径，本级含前几级全部功能点，"
                "未覆盖项请核对是否由其他条款块佐证）"
                if proj.get("std") == "4s" and got > 0 else "")
        evs = [_ev(u["doc"], u["pages"][0], note=f"条款 {u['code']} {u['title']}（{level} 级）")
               for u in a["units"][:cfg.get("max_evidence", 6) or 6]]
        out.append(Finding(
            code="AI-2", title="标准功能点未被材料覆盖", severity=sev,
            message=(f"{proj['project_no']} {proj['name']}（{level} 级）：标准 {total} 个功能点，"
                     f"已比对本项目 {len(a['units'])} 个条款块，覆盖 {got} 个，"
                     f"第 {nums} 项无任何证据" + (f"（如：{lack}）" if lack else "") + tail),
            advice=("对照标准原文补齐未覆盖的功能点，每个功能点都要有能证明它的界面截图，"
                    "不能只写条款号或只截一张总览图。" if proj.get("std") != "4s" else
                    "累计口径下不必为一个条款块凑齐全部功能点：请在本项目材料里把"
                    "前几级要求的功能点也逐一找到落点（同一界面可同时证明多条），"
                    "确实做不到的，在自查表里标注「不适用/未开展」并说明原因。"
                    + ADVICE_NOTE),
            evidence=evs, count=len(missing), source="ai",
            confidence=(0.45 if proj.get("std") == "4s"
                        else (0.75 if ratio < 0.3 else 0.7))))
    out.sort(key=lambda f: (0 if f.severity == WARN else 1, -f.count))
    return _rollup(out, int(cfg.get("max_same_findings") or 10), "同类项目功能点未被覆盖")


# ---------------------------------------------------------------- AI-3 纸质搬家

def ai_paper_migration(ctx, client, cfg) -> list[Finding]:
    """材料是否只是纸质病历扫描/拍照后放进系统。"""
    out = []
    for d in ctx["docs"]:
        pages = [p for p in d.pages if p.source == "ocr" and p.char_count >= 20]
        if len(pages) < 2:
            continue
        sample = []
        for p in pages[:6]:
            sample.append(f"[第{p.index}页]{_clip(p.flat, 180)}")
        prompt = f"""【材料样本】以下是某分册若干页截图经 OCR 识别出的界面文字：

{chr(10).join(sample)[:1100]}

任务：判断这些材料是否只是把纸质病历扫描件/拍照后放进系统，而非系统内真实电子化流程。

判定为纸质搬家的信号：
· 文字是印刷表格字样、竖排、带“第X页共X页”、印刷体页码
· 出现手写签名、印章、盖章字样的描述
· 没有系统界面元素（菜单、按钮、状态栏、选项卡、输入框提示）
· 内容是病历文书正文段落，而非系统功能操作过程
· 日期时间格式是手写习惯（2026.1.5）而非系统生成格式

注意：截图中有系统菜单/按钮/表格控件文字时，即使内容像病历正文，也应判为电子化。

只输出 JSON：
{{"paper_like": false, "confidence": 0, "signals": ["不超过20字的信号"], "reason": "不超过30字"}}"""
        r = client.chat_json(prompt, SYS, max_tokens=400)
        if not r or not r.get("paper_like"):
            continue
        try:
            conf = float(r.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0
        if conf < 3:
            continue
        sig = "；".join(str(s)[:24] for s in (r.get("signals") or [])[:3])
        out.append(Finding(
            code="AI-3", title="疑似纸质病历搬入系统", severity=WARN,
            message=(f"{d.name}：材料特征更像纸质病历扫描件，而非系统内电子流程"
                     + (f"（{sig}）" if sig else "")),
            advice=("电子病历评级的核心是「系统在实际业务中运行」。"
                    "纸质单据扫描入库、拍照上传都属纸质搬家，专家会直接判该功能未实现。"
                    "应截取系统内操作过程界面（含菜单、状态、流转记录）。" + ADVICE_NOTE),
            evidence=[_ev(d, pages[0], snippet=_clip(pages[0].flat, 80), note="样本页")],
            count=1, source="ai", confidence=round(min(conf / 5, 0.95), 2)))
    return out


# ---------------------------------------------------------------- AI-4 危急值闭环

CRITICAL_KEYS = ("危急值", "危急", "panic value", "critical value")
STAGES = (("report", "报告/通知发出"), ("receive", "临床接收确认"),
          ("handle", "处置措施记录"), ("record", "处置后反馈归档"))


def ai_critical_loop(ctx, client, cfg) -> list[Finding]:
    """危急值四环节闭环，逐环节判有无。"""
    out = []
    for d in ctx["docs"]:
        hits = [p for p in d.pages
                if any(k in p.flat for k in CRITICAL_KEYS) and "目录" not in p.flat]
        if not hits:
            continue
        body = "".join(p.flat for p in hits)
        prompt = f"""【材料中涉及危急值的内容】（来自 {len(hits)} 页）
{_clip(body, 1100)}

任务：判断危急值管理是否形成系统内闭环，逐环节判定有无证据：
1. report  报告/通知发出：检验科发出危急值通知（系统消息、弹窗、电话记录）
2. receive 临床接收确认：接收人、接收时间被系统记录
3. handle  处置措施记录：医师处置意见、用药或抢救记录
4. record  处置后反馈归档：处置结果回传、闭环完成标记

严格判定：某环节必须有明确证据文字才算「有」；只有登记本、只有电话口头、只有制度文件都不算系统闭环。

只输出 JSON：
{{"report": true, "receive": true, "handle": true, "record": true, "reason": "不超过30字", "evidence": "最关键的原文片段，不超过30字"}}"""
        r = client.chat_json(prompt, SYS, max_tokens=350)
        if not r:
            continue
        missing = [label for key, label in STAGES if not r.get(key)]
        if not missing:
            continue
        ev = str(r.get("evidence") or "")[:60]
        out.append(Finding(
            code="AI-4", title="危急值闭环缺环节", severity=WARN,
            message=(f"{d.name}：涉及危急值，但系统内未见「{'、'.join(missing)}」环节证据"
                     + (f"（{r.get('reason')}）" if r.get("reason") else "")),
            advice=("危急值必须形成「报告→接收→处置→记录」系统内闭环，"
                    "登记本和电话记录只能作辅助。缺任一环节，该条款按未实现处理。" + ADVICE_NOTE),
            evidence=[_ev(d, hits[0], snippet=ev, note="危急值相关页")],
            count=len(missing), source="ai", confidence=0.7))
    return out


# ---------------------------------------------------------------- 调度

def run_ai(ctx, client, cfg: dict, level: int = 4) -> tuple[list[Finding], dict]:
    """执行全部 AI 规则。任何失败都不抛异常，只记录。"""
    stats = {"enabled": True, "model": client.model, "skipped": [], "units": 0}
    if not client or client.broken:
        stats["enabled"] = False
        stats["reason"] = "模型不可用，AI 层跳过"
        return [], stats

    rules_on = (cfg or {}).get("rules") or {}
    max_units = int((cfg or {}).get("max_units") or 60)

    units = _build_units(ctx, ctx.get("std4s"))
    stats["units"] = len(units)
    if len(units) > max_units:
        # 保留截图多的块（信息量更大），避免长材料把预算耗在无图条款上
        units = sorted(units, key=lambda u: -u["imgs"])[:max_units]
        stats["units_truncated"] = True

    findings: list[Finding] = []
    points_lib, projects = ctx.get("clause_points"), ctx.get("projects") or []
    cfg.setdefault("_unmatched", [])

    jobs = [
        ("L1_说明切题", lambda: ai_explain_quality(units, client, cfg)),
        ("L2_纸质搬家", lambda: ai_paper_migration(ctx, client, cfg)),
        ("L3_条款实质", lambda: ai_clause_points(units, client, cfg, points_lib, level, projects)),
        ("L4_危急值闭环", lambda: ai_critical_loop(ctx, client, cfg)),
    ]
    for key, fn in jobs:
        if not rules_on.get(key, True):
            stats["skipped"].append(key)
            continue
        try:
            got = fn() or []
            findings.extend(got)
            stats[key] = len(got)
        except Exception as e:
            stats["skipped"].append(f"{key}:{type(e).__name__}")
            continue

    # 文字质量不足而没送模型/被模型自报乱码的条款块数——报告里要让人看见，
    # 否则"AI 没发现问题"会被误读成"材料没问题"
    low = int(cfg.get("_ai1_skipped") or 0) + int(cfg.get("_ai1_low") or 0)
    if low:
        stats["low_text_units"] = low
    stats.update(client.stats())
    un = cfg.get("_unmatched") or []
    if un:
        stats["unmatched_clauses"] = un[:20]
        stats["unmatched_count"] = len(un)
    return findings, stats