# -*- coding: utf-8 -*-
"""报告生成：自包含 HTML（含证据标注图内联）+ Excel 整改清单。"""
from __future__ import annotations

import base64
import html
import io
import os
import re
from datetime import datetime

from .models import BLOCKER, INFO, WARN, AuditResult
from .version import version_line as _ver_line

SEV_COLOR = {BLOCKER: "#d63031", WARN: "#e67e00", INFO: "#1e6ec8"}
SEV_BG = {BLOCKER: "#fdecec", WARN: "#fdf4e3", INFO: "#eaf2fb"}


def _img_b64(path: str, max_w: int = 760) -> str:
    try:
        from PIL import Image
        im = Image.open(path)
        if im.width > max_w:
            h = int(im.height * max_w / im.width)
            im = im.resize((max_w, h), Image.LANCZOS)
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "JPEG", quality=78, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def _ratio_chip(r) -> str:
    """材料表述匹配度标签。只作定位参考——标准原文与医院写法差异很大。"""
    if r is None:
        return '<span class="muted">—</span>'
    pct = round(float(r) * 100)
    col = "#0f9d58" if pct >= 34 else ("#e67e00" if pct >= 15 else "#b9bec7")
    return f'<span style="color:{col};font-weight:600">{pct}%</span>'


def _std2025_block(s25: dict) -> str:
    """2025 版「官方指标要求对照」：按角色分组列出本级要交的每一条原文。

    这是报告的主交付物——医院真正需要的是「这一级要交哪几条」，
    而不是一句「材料不全」。关键词匹配率仅作定位参考放在最后一列。
    """
    reqs = s25.get("requirements") or []
    level = s25.get("level") or ""
    groups: dict[tuple, list] = {}
    for it in reqs:
        groups.setdefault((it.get("role_no") or "", it.get("role") or ""), []).append(it)

    first_open = True
    blocks = []
    for (rno, rname), items in groups.items():
        rows = []
        for it in items:
            dq = it.get("dq") or ""
            rows.append(
                f'<tr><td class="rcode">{html.escape(str(it.get("code") or ""))}</td>'
                f'<td class="rproj">{html.escape(it.get("project") or "")}</td>'
                f'<td class="rbody">{html.escape(it.get("content") or "")}</td>'
                f'<td class="rdq">{html.escape(dq) if dq else "<span class=muted>—</span>"}</td>'
                f'<td class="rratio">{_ratio_chip(it.get("ratio"))}</td></tr>')
        opened = " open" if first_open else ""
        first_open = False
        blocks.append(
            f'<details class="rg"{opened}><summary><b>{html.escape(rno)} {html.escape(rname)}</b>'
            f'<span class="cnt">{len(items)} 条</span></summary>'
            f'<table class="req"><thead><tr><th>代码</th><th>业务项目</th>'
            f'<th>本级主要评价内容（官方原文）</th><th>数据质量评价内容</th>'
            f'<th>表述<br>匹配</th></tr></thead><tbody>{"".join(rows)}</tbody></table></details>')

    mstat = s25.get("matrix_stats") or {}
    src = s25.get("items_source") or ""
    note = s25.get("items_note") or ""
    return f"""<h2>2025 版 {html.escape(str(level))} 级指标要求对照<span class="h2note">官方附表还原 · 该级共 {len(reqs)} 条 · 按 12 个工作角色分组</span></h2>
<div class="aibox">2025 版改为赋分制：关键功能 5 分 / 推荐功能 3 分 / 可选功能 1 分，
<b>角色得分需超过本级总分的 80%</b>，且 12 个角色累计总分也需超 80%；
评为某级必须同时达到前一级别要求。下表是<b>该级要交的全部指标原文</b>——
逐条准备界面截图与「实现方式说明」，说明里要点明系统模块、字段与流转。
<br>数据来源：{html.escape(src[:110])}。{html.escape(note[:90])}
<br><span class="muted">末列「表述匹配」= 材料里能找到多少该条的 4 字片段，
仅用于快速定位要补的地方，<b>不代表该功能未实现</b>（标准写「下达申请时可获得检验、检查项目信息」，
医院写「开单时自动带出标本类型」，语义一致但字面不同）。</span></div>
{''.join(blocks)}"""


def _check_chip(r: dict) -> str:
    """4S 应用范围佐证状态：达标绿 / 低于门槛红 / 缺失橙 / 整节未见灰。

    「已应用（用量佐证）」与「已应用」都算达标——标准只要求「有应用」，
    用量证据（接收 186 例、日均 3,400 条）比口头「有应用」更硬。
    """
    txt = r.get("check_text") or "—"
    checks = r.get("checks") or []
    if "missing_section" in checks:
        col = "#b9bec7"
    elif "low_ratio" in checks:
        col = "#d63031"
    elif "no_ratio" in checks:
        col = "#e67e00"
    elif "no_apply" in checks:
        col = "#e67e00"
    else:
        col = "#0f9d58"
    why = (r.get("apply_why") or "").strip()
    tip = f' title="{html.escape(why)}"' if why else ""
    return f'<span style="color:{col};font-weight:600"{tip}>{html.escape(txt)}</span>'


def _std4s_block(s4: dict) -> str:
    """智慧服务（4S）「N 级要求对照」：按 5 个类别折叠 17 个项目，累计列出功能点。

    与 2025 版块的两个差别，都是原文规定：
      · 功能点按 1—N 级**累计**（「评为某一级别必须达到前几级相应的要求」），
        表里用灰字标前几级、加粗标本级新增，避免医院只按本级一条截图；
      · 每个项目要标**基本项/选择项**，因为附件2 的达标门槛就是按这个算的。
    """
    reqs = s4.get("requirements") or []
    level = s4.get("level") or ""
    quota = s4.get("quota") or {}
    pres = s4.get("presence") or {}

    # 归属标记：基本项必须全达标，视觉上要比选择项显眼
    def kind_chip(basic: bool) -> str:
        return ('<span class="kbasic">基本项</span>' if basic
                else '<span class="kopt">选择项</span>')

    def pts_html(r: dict) -> str:
        rows = []
        for p in r.get("points") or []:
            new = int(p.get("level") or 0) == int(level)
            cls = "rnew" if new else "rold"
            rows.append(f'<div class="{cls}"><span class="lvtag">L{p.get("level")}</span>'
                        f'{html.escape(p.get("text") or "")}</div>')
        return "".join(rows) or '<span class="muted">—</span>'

    groups: dict[str, list] = {}
    for r in reqs:
        groups.setdefault(r.get("category") or "其他", []).append(r)

    first_open = True
    blocks = []
    for cat, items in groups.items():
        rows = []
        for r in items:
            meta = []
            if r.get("pages"):
                meta.append("第 " + ",".join(str(x) for x in r["pages"][:3])
                            + ("…" if len(r["pages"]) > 3 else "") + " 页")
            if r.get("imgs"):
                meta.append(f'{r["imgs"]} 图')
            else:
                meta.append("无截图")
            # goal 原文形如「功能描述 应用范围：…」，后半段与「有效应用范围」列重复，
            # 直接硬截 40 字会切在词中间（「占总预」），改为按「应用范围」切掉并给全文 title
            g = (r.get("goal") or "").strip()
            g = re.split(r"\s*应用范围\s*[：:]", g)[0].strip() or g
            goal = (f'<div class=rgoal title="{html.escape(g)}">{html.escape(g)}</div>'
                    if g else "")
            rows.append(
                f'<tr><td class="rproj"><b>{int(r.get("no") or 0):02d} '
                f'{html.escape(r.get("project") or "")}</b>{goal}'
                f'<div class=rgoal>{html.escape(" · ".join(meta))}</div></td>'
                f'<td class="rkind">{kind_chip(bool(r.get("basic")))}</td>'
                f'<td class="rapply">{html.escape(r.get("apply") or "")}'
                f'<div class=rapplyt>{"按实际比例计分" if r.get("apply_type") == "ratio" else "有应用记 100%，未应用记 0"}</div></td>'
                f'<td class="rbody">{pts_html(r)}</td>'
                f'<td class="rratio">{_check_chip(r)}</td></tr>')
        opened = " open" if first_open else ""
        first_open = False
        n_basic = sum(1 for r in items if r.get("basic"))
        blocks.append(
            f'<details class="rg"{opened}><summary><b>{html.escape(cat)}</b>'
            f'<span class="cnt">{len(items)} 个项目 · 基本项 {n_basic}</span></summary>'
            f'<table class="req"><thead><tr><th>业务项目</th><th>归属</th>'
            f'<th>有效应用范围</th><th>功能要求（1—{html.escape(str(level))} 级累计）</th>'
            f'<th>应用范围<br>佐证</th></tr></thead><tbody>{"".join(rows)}</tbody></table></details>')

    miss = pres.get("missing") or []
    miss_html = ""
    if miss and pres.get("organized"):
        names = "、".join(f'{m["no"]} {html.escape(m["project"])}' for m in miss[:8])
        miss_html = (f'<div class="warnbox"><b>材料中未见 {len(miss)} 个业务项目：</b>'
                     f'{names}{"…" if len(miss) > 8 else ""}。'
                     f'若其中含基本项，材料层面即已不可能达标。</div>')
    elif not pres.get("organized"):
        miss_html = (f'<div class="aibox">材料中只认出 {len(pres.get("found") or [])} 个业务项目名'
                     f'（共 17 个），说明本批材料不是按标准目录组织的（可能只交了某一分册），'
                     f'<b>本次不判缺项</b>。</div>')

    min_score = quota.get("min_score")
    score_txt = ""
    if min_score is not None:
        score_txt = (f'；总分<b>≥{min_score} 分</b>'
                     f'（17 项目 × {html.escape(str(level))} 级 = 满分 {quota.get("score_full")}，'
                     f'最低线为 60%）')
    opt_txt = ""
    if quota.get("option_total"):
        opt_txt = (f'；选择项 {quota["option_total"]} 个中<b>至少 {quota["option_need"]} 个</b>达标'
                   f'（比例类应用≥50%）')

    return f"""<h2>智慧服务 {html.escape(str(level))} 级要求对照<span class="h2note">官方附件3 还原 · 17 个项目 / {s4.get('points_total', 0)} 个功能点（1—{html.escape(str(level))} 级累计）· 按 5 个类别分组</span></h2>
<div class="aibox">整体分级三项硬门槛（附件2）：基本项 <b>{quota.get('basic_count', '')} 个须全部达标</b>（比例类项目应用≥80%）{opt_txt}{score_txt}。
<br><b>累计口径</b>：原文「评为某一级别必须达到前几级相应的要求」，下表已把 1—{html.escape(str(level))} 级要求累积列出——<span class="rold" style="display:inline"><span class="lvtag">L1</span>灰字为前几级要求</span>，<span class="rnew" style="display:inline"><span class="lvtag">L{html.escape(str(level))}</span>加粗为本级新增</span>；只截本级界面会漏掉前几级。
<br>数据来源：{html.escape((s4.get('doc_no') or ''))} 附件3（官网 docx 直读，非 OCR）。
<br><span class="muted">末列「应用范围佐证」= 材料里自己写的有效应用范围（比例数值或「有应用」说明）。
它是评分公式的乘数（综合评分 = 功能评分 × 应用范围评分），<b>缺失即该项目按 0 分计</b>；
材料自述比例低于门槛的会直接标红，请按原文核对后决定补数据还是换项目。</span></div>
{miss_html}
{''.join(blocks)}"""


def _md(s: str) -> str:
    """转义 + 处理 **粗体**。

    规则层的 message/advice 里用 ** 强调关键词（源文件里好读），直接 html.escape
    会把星号原样吐到页面上（报告里满屏「**全部达标**」）。这里统一转成 <b>。
    """
    t = html.escape(s or "")
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)


def build_html(result: AuditResult, annot_dir: str = "") -> str:
    s = result.summary()
    annot = result.stats.get("annot") or {}
    score = s["score"]
    color = "#0f9d58" if score >= 90 else ("#e67e00" if score >= 75 else "#d63031")

    rows, ai_rows = [], []
    for i, f in enumerate(result.findings, 1):
        sev = f.severity
        evs = []
        # 证据页缩略图只嵌第一张：一条结论挂 6 张整页图会把整行撑到近千像素，
        # 右侧三列全是空白；其余证据保留文字定位（页码 + 摘录），完整清单在 Excel。
        for idx, ev in enumerate(f.evidence):
            key = f"{ev.doc}|{ev.page}"
            img = ""
            if idx == 0 and annot.get(key):
                p = os.path.join(annot_dir, annot[key])
                if os.path.exists(p):
                    b64 = _img_b64(p)
                    if b64:
                        img = f'<img class="shot" src="{b64}" alt="证据页">'
            snip = html.escape(ev.snippet or "")
            evs.append(
                f'<div class="ev"><div class="evmeta">{html.escape(ev.doc)} · 第 {ev.page} 页'
                f'{" · " + html.escape(ev.note) if ev.note else ""}</div>'
                f'{f"<div class=snip>{snip}</div>" if snip else ""}{img}</div>')
        if len(f.evidence) > 4:
            evs = evs[:4] + [f'<div class="evmeta">另有 {len(f.evidence) - 4} 处证据，'
                             f'完整清单见 Excel「问题清单」页</div>']
        _row = f"""
        <tr>
          <td class="num">{i}</td>
          <td><span class="badge" style="background:{SEV_BG[sev]};color:{SEV_COLOR[sev]}">{f.code}</span></td>
          <td class="title">{_md(f.title)}</td>
          <td class="msg">{_md(f.message)}</td>
          <td class="adv">{_md(f.advice)}</td>
          <td class="evs">{''.join(evs) if evs else '<span class="muted">—</span>'}</td>
        </tr>"""
        (ai_rows if f.source == "ai" else rows).append(_row)

    files = "".join(
        f"<tr><td>{html.escape(f['name'])}</td><td>{html.escape(f['kind'])}</td>"
        f"<td>{f['pages']}</td><td>{f['toc']}</td>"
        f"<td>{f.get('ocr_pages', 0)}" + (f"（纯图 {f.get('ocr_only_pages')}）"
                                          if f.get("ocr_only_pages") else "") + "</td>"
        f"<td>{html.escape(f['hospital'] or '—')}</td></tr>"
        for f in result.files)

    # ---------- AI 语义提示区块（与规则结论物理隔离） ----------
    ai = st_ai = (result.stats.get("ai") or {})
    ai_total = len(ai_rows)
    if not st_ai.get("enabled"):
        ai_card = ('<div class="card"><b style="color:#9ca3af">—</b>'
                   '<span>AI 语义审核（未启用）</span></div>')
        ai_block = ('<h2>AI 语义提示</h2><div class="ainote muted">本次未启用 AI 语义审核'
                    + (f"（{html.escape(str(st_ai.get('reason')))}）" if st_ai.get("reason") else "")
                    + "。上方结论全部来自规则引擎。</div>")
    else:
        ai_card = (f'<div class="card"><b style="color:#6d4aff">{ai_total}</b>'
                   f'<span>AI 语义提示（不计入评分）</span></div>')
        # 全命中缓存时 calls=0，只显示调用次数会让人以为 AI 没干活，故合并计数
        n_calls = int(st_ai.get("calls") or 0)
        n_hits = int(st_ai.get("cache_hits") or 0)
        meta = (f"模型 <b>{html.escape(str(st_ai.get('model') or '-'))}</b> · "
                f"判定 {n_calls + n_hits} 次"
                + (f"（其中 {n_hits} 次命中缓存，结论与首次完全一致）" if n_hits else "")
                + (f" · 平均 {st_ai.get('avg_ms', 0)}ms" if n_calls else ""))
        low_n = int(st_ai.get("low_text_units") or 0)
        if low_n:
            un_html_low = (f'<div class="ainote">另有 <b>{low_n}</b> 个条款块的文字识别质量过低'
                           f'（扫描件自带的乱码文字层），<b>未送 AI 判定</b>——'
                           f'这类条款请人工核对原截图，不要据"AI 无结论"判断其合规。</div>')
        else:
            un_html_low = ""
        un = st_ai.get("unmatched_clauses") or []
        un_html = ""
        if un:
            un_html = (f'<div class="ainote">另有 <b>{st_ai.get("unmatched_count", len(un))}</b> '
                       f'条材料条款因标题对不上标准项目名，未做功能点覆盖判定：'
                       f'{html.escape("、".join(un[:8]))}'
                       f'{"…" if len(un) > 8 else ""}（可在 rules/ai.yaml 的 project_alias 里配映射）</div>')
        body = (''.join(ai_rows) if ai_rows
                else '<tr><td colspan=6 class="muted">AI 未发现语义类问题</td></tr>')
        ai_block = f"""<h2>AI 语义提示<span class="h2note">本地大模型判定 · 仅供参考，需人工复核，不计入评分</span></h2>
<div class="aibox">{meta}</div>{un_html_low}{un_html}
<table><thead><tr><th></th><th>规则</th><th>检查项</th><th>判定结论</th><th>整改建议</th><th>证据定位</th></tr></thead>
<tbody>{body}</tbody></table>"""

    ocr_info = result.stats.get("ocr") or {}
    st = result.stats
    cov = st.get("coverage") or {}
    scope = (cov.get("scope") or st.get("scope") or "both")
    scope_label = st.get("scope_label") or ("仅选择项口径" if scope == "option" else "全量口径")
    scope_reason = st.get("scope_reason") or ""
    cov_html = ""
    is_gate = cov.get("mode") == "gate"
    if cov:
        lv = cov.get("level", "")
        if is_gate:
            cov_html = (
                f'<div class="card"><b>{cov.get("gates_total", 0) - cov.get("gates_missing", 0)}'
                f'/{cov.get("gates_total", 0)}</b><span>{lv}级条文门槛有证据</span></div>'
                f'<div class="card"><b>{cov.get("projects_found", 0)}/{cov.get("projects_total", 0)}</b>'
                f'<span>38个业务项目出现数</span></div>')
        elif cov.get("mode") == "4s":
            # 4S 不按「基本项覆盖数」打分（口径是累计 + 应用范围比例），
            # 这里只回答「材料里有没有这个项目」，避免出现无意义的 0/0
            s4x = st.get("std4s") or {}
            qx = s4x.get("quota") or {}
            pres = s4x.get("presence") or {}
            found = pres.get("found") or []
            basic_nos = {b["no"] for b in (qx.get("basic") or [])}
            bf = len([n for n in found if n in basic_nos])
            cov_html = (
                f'<div class="card"><b>{len(found)}/{cov.get("projects_total", 17)}</b>'
                f'<span>业务项目已有材料</span></div>'
                f'<div class="card"><b>{bf}/{len(basic_nos)}</b>'
                f'<span>{lv}级基本项有材料 · 须全部达标</span></div>')
        elif scope == "option":
            cov_html = (
                f'<div class="card"><b>不评价</b>'
                f'<span>基本项（本次未提交）</span></div>'
                f'<div class="card"><b>{cov.get("option_covered", 0)}/{cov.get("need_option", 0)}</b>'
                f'<span>{lv}级选择项达标 / 要求</span></div>')
        else:
            cov_html = (
                f'<div class="card"><b>{cov.get("basic_covered", 0)}/{cov.get("basic_total", 0)}</b>'
                f'<span>{lv}级基本项已覆盖</span></div>'
                f'<div class="card"><b>{cov.get("option_covered", 0)}/{cov.get("need_option", 0)}</b>'
                f'<span>选择项达标 / 要求</span></div>')

    # ---- 标准版本标识 + 2025 版门槛核验明细
    std = st.get("standard") or ""
    std_name = st.get("standard_name") or ""
    std_doc_no = st.get("standard_doc_no") or ""
    std_pill = ""
    std_block = ""
    if std_name:
        std_pill = (f'<span class="pill" style="margin-left:6px;background:#e0f2fe;color:#075985">'
                    f'标准：{html.escape(std_name[:34])}</span>')
    s25 = st.get("std2025") or {}
    s4 = st.get("std4s") or {}
    if s4.get("requirements"):
        std_block = _std4s_block(s4)
    elif s25.get("requirements"):
        std_block = _std2025_block(s25)
    elif s25.get("categories"):
        cat_rows = []
        for cat, c in s25["categories"].items():
            ok = c["total"] - c["missing"]
            color = "#0f9d58" if c["missing"] == 0 else ("#d63031" if c.get("severity") == "warn" else "#e67e00")
            lack = "、".join(c.get("missing_titles") or []).replace("**", "") or "—"
            cat_rows.append(
                f'<tr><td><b>{html.escape(c["label"])}</b></td>'
                f'<td style="color:{color};font-weight:600">{ok}/{c["total"]}</td>'
                f'<td class="muted">{html.escape(lack)}</td></tr>')
        std_block = f"""<h2>2025 版条文门槛自查<span class="h2note">关键词级对照 · 仅提示，不作判定</span></h2>
<table><thead><tr><th>类别</th><th>有对应表述 / 门槛数</th><th>未找到对应表述的门槛</th></tr></thead>
<tbody>{''.join(cat_rows)}</tbody></table>
"""
    generated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rep_title = ("智慧服务分级评估实证材料 · 自动审核报告"
                 if s4.get("requirements") else "电子病历评级实证材料 · 自动审核报告")

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(rep_title)}</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#f6f7f9;color:#1c1f23;font:14px/1.65 -apple-system,"Microsoft YaHei",sans-serif}}
.wrap{{max-width:1180px;margin:0 auto;padding:28px 20px 60px}}
h1{{font-size:22px;font-weight:600;margin:0 0 4px}}
.sub{{color:#6b7280;font-size:13px}}
.hero{{background:#fff;border:1px solid #e5e7eb;border-top:3px solid #1a4f8a;border-radius:12px;padding:22px 24px;margin:18px 0;
 box-shadow:0 1px 2px rgba(16,24,40,.04), 0 14px 32px -24px rgba(16,24,40,.45)}}
.scoreline{{display:flex;gap:28px;align-items:center;flex-wrap:wrap;margin-top:14px}}
.score{{font-size:44px;font-weight:600;line-height:1;color:{color}}}
.score small{{font-size:14px;color:#6b7280;font-weight:400}}
.pill{{display:inline-block;padding:3px 10px;border-radius:20px;font-size:12px;background:#eef2ff;color:#3730a3}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(116px,1fr));gap:12px;margin-top:16px}}
.h2note{{font-size:12px;font-weight:400;color:#6b7280;margin-left:10px}}
.aibox{{background:#f5f3ff;border:1px solid #ddd6fe;border-radius:8px;padding:10px 14px;font-size:13px;color:#4c1d95;margin-bottom:10px}}
.ainote{{font-size:12px;color:#6b7280;margin:-4px 0 10px;line-height:1.6}}
.card{{flex:1;min-width:130px;background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:12px 14px;
 box-shadow:0 1px 2px rgba(16,24,40,.03)}}
.card b{{display:block;font-size:22px;font-weight:600}}
.card span{{color:#6b7280;font-size:12px}}
table{{width:100%;border-collapse:separate;border-spacing:0;background:#fff;border:1px solid #e5e7eb;border-radius:10px;overflow:hidden;
 box-shadow:0 1px 2px rgba(16,24,40,.03)}}
th{{background:#f3f4f6;text-align:left;font-weight:500;font-size:12px;color:#4b5563;padding:10px 12px}}
td{{padding:12px;border-top:1px solid #eef0f3;vertical-align:top;font-size:13px}}
tr:hover td{{background:#fafbfc}}
.num{{color:#9ca3af;width:34px}}
.badge{{display:inline-block;padding:1px 7px;border-radius:5px;font-size:11px;font-family:ui-monospace,monospace}}
.title{{font-weight:500;width:170px}}
.msg{{width:270px}}
.adv{{color:#4b5563;width:250px}}
.evs{{width:300px}}
.ev{{margin-bottom:10px}}
.evmeta{{font-size:11px;color:#6b7280;margin-bottom:3px}}
.snip{{font-family:ui-monospace,monospace;font-size:11px;background:#f3f4f6;padding:3px 6px;border-radius:4px;margin-bottom:4px;word-break:break-all}}
.shot{{max-width:100%;border:1px solid #e5e7eb;border-radius:6px;display:block}}
.muted{{color:#c0c4cc}}
h2{{font-size:15px;font-weight:600;margin:30px 0 10px}}
.foot{{margin-top:34px;color:#9ca3af;font-size:12px;border-top:1px solid #e5e7eb;padding-top:14px}}
.foot .v{{display:inline-block;margin-top:8px;padding:3px 9px;border:1px solid #e5e7eb;border-radius:999px;
 background:#fff;color:#6b7280;font-family:ui-monospace,monospace;font-size:11px}}
details.rg{{background:#fff;border:1px solid #e5e7eb;border-radius:10px;margin-bottom:10px;overflow:hidden}}
details.rg>summary{{list-style:none;cursor:pointer;padding:11px 14px;background:#fafbfc;font-size:13px;display:flex;gap:10px;align-items:center}}
details.rg>summary::-webkit-details-marker{{display:none}}
details.rg>summary::before{{content:"▸";color:#9ca3af;font-size:11px}}
details.rg[open]>summary::before{{content:"▾"}}
details.rg>summary .cnt{{margin-left:auto;color:#6b7280;font-size:12px;font-weight:400}}
table.req{{border-radius:0}}
table.req td{{font-size:12.5px;line-height:1.6}}
.rcode{{font-family:ui-monospace,monospace;white-space:nowrap;width:66px;color:#6b7280}}
.rproj{{width:104px;color:#111827}}
.rdq{{width:196px;color:#4b5563;font-size:11.5px}}
.rratio{{width:54px;text-align:right}}
.rnew{{color:#111827;font-weight:600;margin-bottom:2px}}
.rold{{color:#6b7280;margin-bottom:2px}}
.lvtag{{display:inline-block;min-width:22px;font-size:10px;font-family:ui-monospace,monospace;color:#6b7280;margin-right:5px}}
.kbasic{{display:inline-block;padding:1px 6px;border-radius:5px;font-size:11px;background:#fee2e2;color:#991b1b;white-space:nowrap}}
.kopt{{display:inline-block;padding:1px 6px;border-radius:5px;font-size:11px;background:#eef2ff;color:#3730a3;white-space:nowrap}}
.rkind{{width:64px}}
.rapply{{width:172px;color:#4b5563;font-size:11.5px}}
.rapplyt{{color:#9ca3af;font-size:10.5px;margin-top:2px}}
.rgoal{{color:#9ca3af;font-size:10.5px;margin-top:2px;font-weight:400}}
.warnbox{{background:#fef2f2;border:1px solid #fecaca;border-radius:8px;padding:10px 14px;font-size:13px;color:#991b1b;margin-bottom:10px}}
</style></head><body><div class="wrap">
<h1>{html.escape(rep_title)}</h1>
<div class="sub">依据 {html.escape(std_name or '《智慧医疗分级评价方法及标准（2025版）》')}{('（' + html.escape(std_doc_no) + '）') if std_doc_no else ''} 实证材料规范 · 生成于 {generated}
· 引擎 {html.escape(str(ocr_info.get('backend','-')))} / 条款库 {st.get('clause_lib',0) or 0} 条
· 工具版本 {html.escape(_ver_line())}</div>

<div class="hero">
  <div class="scoreline">
    <div><div class="score">{score}<small> / 100</small></div>
    <div class="sub" style="margin-top:6px">材料合规度评分</div></div>
    <div><span class="pill">{html.escape(s['grade'])}</span>
    <span class="pill" style="margin-left:6px;background:#fef3c7;color:#92400e">口径：{html.escape(scope_label)}</span>
    {std_pill}
    <div class="sub" style="margin-top:8px">共 {s['total']} 项问题 · 用时 {result.elapsed_ms/1000:.1f}s</div></div>
  </div>
  <div class="sub" style="margin-top:8px">{html.escape(scope_reason)}</div>
  <div class="cards">
    <div class="card"><b style="color:#d63031">{s['blocker']}</b><span>必改项（影响合格判定）</span></div>
    <div class="card"><b style="color:#e67e00">{s['warn']}</b><span>高风险（易被专家扣分）</span></div>
    <div class="card"><b style="color:#1e6ec8">{s['info']}</b><span>提示项（建议自查）</span></div>
    <div class="card"><b>{st.get('total_pages','-')}</b><span>材料总页数</span></div>
    <div class="card"><b>{st.get('ocr_pages','-')}</b><span>OCR 识别页（含截图叠加）</span></div>
    {ai_card}
    {cov_html}
  </div>
</div>

<h2>分册信息</h2>
<table><thead><tr><th>文件</th><th>识别分册</th><th>页数</th><th>书签数</th><th>OCR 页（含叠加）</th><th>院名线索</th></tr></thead>
<tbody>{files or '<tr><td colspan=6 class="muted">无</td></tr>'}</tbody></table>

{std_block}

<h2>问题清单（按严重度排序）<span class="h2note">规则引擎判定 · 结论确定、可复现，计入评分</span></h2>
<table><thead><tr><th></th><th>规则</th><th>检查项</th><th>判定结论</th><th>整改建议</th><th>证据定位</th></tr></thead>
<tbody>{''.join(rows) or '<tr><td colspan=6 class="muted">未发现问题</td></tr>'}</tbody></table>

{ai_block}

<div class="foot">
本报告分两部分：<b>问题清单</b>来自规则引擎，结论确定、可复现，计入评分；
<b>AI 语义提示</b>来自本地大模型，用于发现「说明是否切题」「是否纸质搬家」「功能点是否真覆盖」等
规则判不了的语义问题，仅作整改线索，需人工复核后再定性。
材料真实性、合规性最终由医院负责，提交前请按报告逐项复核并组织交叉审核。
<span class="v">{html.escape(_ver_line())}</span>
</div>
</div></body></html>"""


def build_xlsx(result: AuditResult, out_path: str):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "问题清单"
    head = ["序号", "来源", "规则号", "级别", "检查项", "判定结论", "整改建议", "涉及文件", "页码", "原文摘录"]
    ws.append(head)
    for c in range(1, len(head) + 1):
        ws.cell(1, c).font = Font(bold=True, color="FFFFFF")
        ws.cell(1, c).fill = PatternFill("solid", fgColor="444B55")
    for i, f in enumerate(result.findings, 1):
        pages = ", ".join(f"P{e.page}" for e in f.evidence[:8]) or ""
        docs = ", ".join(sorted({e.doc for e in f.evidence})) or ""
        snip = " | ".join(e.snippet for e in f.evidence[:3] if e.snippet)
        # 单元格里不渲染 markdown，规则层的 **强调** 要落成纯文本，否则星号外露
        plain = lambda s: (s or "").replace("**", "")
        ws.append([i, "AI提示" if f.source == "ai" else "规则",
                   f.code, {"blocker": "必改", "warn": "高风险", "info": "提示"}[f.severity],
                   plain(f.title), plain(f.message), plain(f.advice), docs, pages, plain(snip)])
        fill = {"blocker": "FDE8E8", "warn": "FDF3E0", "info": "E9F1FB"}[f.severity]
        for c in range(1, len(head) + 1):
            ws.cell(i + 1, c).fill = PatternFill("solid", fgColor=fill)
            ws.cell(i + 1, c).alignment = Alignment(wrap_text=True, vertical="top")
    widths = [6, 8, 9, 9, 24, 46, 44, 26, 14, 40]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = w
    ws.freeze_panes = "A2"

    ws2 = wb.create_sheet("分册信息")
    ws2.append(["文件", "分册", "页数", "书签数", "OCR页", "其中纯图识别", "院名线索"])
    for f in result.files:
        ws2.append([f["name"], f["kind"], f["pages"], f["toc"],
                    f.get("ocr_pages", 0), f.get("ocr_only_pages", 0), f["hospital"]])
    for i, w in enumerate([46, 14, 8, 8, 9, 13, 22], 1):
        ws2.column_dimensions[chr(64 + i)].width = w

    ws3 = wb.create_sheet("汇总")
    s = result.summary()
    cov = result.stats.get("coverage") or {}
    ws3.append(["审核时间", result.finished_at])
    ws3.append(["评价标准", result.stats.get("standard_name") or ""])
    ws3.append(["标准文号", result.stats.get("standard_doc_no") or ""])
    ws3.append(["评级口径", result.stats.get("scope_label") or "全量口径"])
    ws3.append(["口径说明", result.stats.get("scope_reason") or ""])
    ws3.append(["目标级别", cov.get("level", "")])
    ws3.append(["合规度评分", s["score"]])
    ws3.append(["结论", s["grade"]])
    ws3.append(["必改项", s["blocker"]])
    ws3.append(["高风险项", s["warn"]])
    ws3.append(["提示项", s["info"]])
    ws3.append(["AI 语义提示", f"{s.get('ai_total', 0)} 条（其中高风险 {s.get('ai_warn', 0)}，"
                               f"不计入评分，需人工复核）"])
    _s25 = result.stats.get("std2025") or {}
    if _s25.get("requirements"):
        ws3.append(["本级指标要求", f"{len(_s25['requirements'])} 条（见「2025版指标要求」）"])
        ws3.append(["指标矩阵来源", (_s25.get("items_source") or "")[:120]])
    _s4 = result.stats.get("std4s") or {}
    if _s4.get("requirements"):
        _q = _s4.get("quota") or {}
        ws3.append(["本级要求", f"{len(_s4['requirements'])} 个项目 / "
                                f"{_s4.get('points_total', 0)} 个功能点（见「智慧服务要求」）"])
        ws3.append(["基本项", f"{_q.get('basic_count')} 个须全部达标（比例类应用≥80%）"])
        ws3.append(["选择项", f"{_q.get('option_total')} 个中至少 {_q.get('option_need')} 个达标"
                              f"（比例类应用≥50%）"])
        ws3.append(["最低总分", f"{_q.get('min_score')} 分（17 项目 × "
                                f"{_q.get('level')} 级 = 满分 {_q.get('score_full')}）"])
    ws3.append(["材料总页数", result.stats.get("total_pages", "")])
    ws3.append(["OCR 页数", result.stats.get("ocr_pages", "")])
    ws3.column_dimensions["A"].width = 16
    ws3.column_dimensions["B"].width = 26

    s25 = result.stats.get("std2025") or {}
    if s25.get("requirements"):
        # 指标要求对照：医院直接按这张表逐条准备截图与说明
        ws5 = wb.create_sheet("2025版指标要求")
        head5 = ["代码", "角色", "业务项目", "级别", "主要评价内容（官方原文）",
                 "数据质量评价内容", "原附表页", "表述匹配", "材料是否覆盖（人工填）"]
        ws5.append(head5)
        for c in range(1, len(head5) + 1):
            ws5.cell(1, c).font = Font(bold=True, color="FFFFFF")
            ws5.cell(1, c).fill = PatternFill("solid", fgColor="444B55")
        for it in s25["requirements"]:
            r = it.get("ratio")
            ws5.append([it.get("code"), it.get("role"), it.get("project"), it.get("level"),
                        it.get("content"), it.get("dq"), it.get("page"),
                        (f"{round(float(r) * 100)}%" if r is not None else ""), ""])
        for row in ws5.iter_rows(min_row=2, max_row=ws5.max_row):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        for i, w in enumerate([10, 12, 20, 6, 72, 34, 8, 9, 16], 1):
            ws5.column_dimensions[chr(64 + i)].width = w
        ws5.freeze_panes = "E2"

    if s25.get("categories"):
        ws4 = wb.create_sheet("2025版门槛自查")
        ws4.append(["类别", "门槛数", "有对应表述", "未找到对应表述的门槛"])
        for _cat, c in s25["categories"].items():
            ws4.append([c.get("label", ""), c.get("total", 0),
                        c.get("total", 0) - c.get("missing", 0),
                        "、".join(c.get("missing_titles") or []).replace("**", "")])
        ws4.append([])
        ws4.append(["说明", (s25.get("note") or "")[:300]])
        for i, w in enumerate([22, 9, 12, 70], 1):
            ws4.column_dimensions[chr(64 + i)].width = w

    s4 = result.stats.get("std4s") or {}
    if s4.get("requirements"):
        # 智慧服务要求：17 行，医院按这张表逐项目准备截图与有效应用范围佐证。
        # 「目标级是否达标 / 应用范围比例 / 项目得分」留空人工填——这三项要看过
        # 界面与统计数据才能定，系统不替医院编数。
        ws6 = wb.create_sheet("智慧服务要求")
        head6 = ["序号", "类别", "业务项目", "归属（目标级）", "有效应用范围",
                 "功能要求（1—N 级累计）", "本级新增功能点", "应用范围佐证（材料自述）",
                 "佐证依据（系统认定）", "待整改项", "所在页", "目标级是否达标（人工填 是/否）",
                 "应用范围比例（人工填 %）", "项目得分（功能等级×比例）", "备注"]
        ws6.append(head6)
        CHK_LABEL = {"missing_section": "整节未见", "no_ratio": "未给比例",
                     "low_ratio": "比例低于门槛", "no_apply": "未说明有应用",
                     "no_period": "缺统计区间", "no_shot": "无截图",
                     "apply_ok": "有用量无比例"}
        for c in range(1, len(head6) + 1):
            ws6.cell(1, c).font = Font(bold=True, color="FFFFFF")
            ws6.cell(1, c).fill = PatternFill("solid", fgColor="444B55")
        for r in s4["requirements"]:
            cum = "；".join(f"L{p.get('level')} {p.get('text')}" for p in (r.get("points") or []))
            new = "；".join(r.get("new_at_level") or [])
            issues = "；".join(CHK_LABEL.get(c, c) for c in (r.get("checks") or []))
            pages = "、".join(str(x) for x in (r.get("pages") or [])[:6])
            ws6.append([
                r.get("no"), r.get("category"), r.get("project"),
                "基本项" if r.get("basic") else "选择项",
                r.get("apply"), cum, new, r.get("check_text"),
                (r.get("apply_why") or ""), issues, pages,
                "", "", "", (r.get("goal") or "")[:80],
            ])
        for row in ws6.iter_rows(min_row=2, max_row=ws6.max_row):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        q = s4.get("quota") or {}
        ws6.append([])
        ws6.append(["说明", f"整体分级三项硬门槛：基本项 {q.get('basic_count')} 个全部达标"
                            f"（比例类应用≥80%）；选择项 {q.get('option_total')} 个中至少 "
                            f"{q.get('option_need')} 个达标（比例≥50%）；总分≥{q.get('min_score')}"
                            f"（17 项目 × {q.get('level')} 级 = 满分 {q.get('score_full')}）。"])
        ws6.append(["说明", "功能要求为 1—N 级累计（原文：评为某一级别必须达到前几级相应要求）；"
                            "「包括」要求其后所列功能全部实现，「如」至少实现 1 项。"])
        ws6.append(["说明", "「应用范围佐证」取自材料原文（比例数值）；「佐证依据」是系统据以"
                            "认定「已应用」的那句话——已有上线表述、或给出了应用量（例数/人次/"
                            "月均次数等）均算通过，标准原文只要求「并有应用」，不要求写出这三个字。"])
        for i, w in enumerate([6, 12, 18, 12, 26, 68, 40, 16, 30, 24, 12, 16, 16, 18, 24], 1):
            ws6.column_dimensions[chr(64 + i)].width = w
        ws6.freeze_panes = "D2"

    wb.save(out_path)
