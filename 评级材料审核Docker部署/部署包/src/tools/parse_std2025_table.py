# -*- coding: utf-8 -*-
"""把 OCR 结果还原成《智慧医疗分级评价方法及标准（2025版）》的指标矩阵。

附表版式（横置宽表，每页 6 列）：
    项目序号 | 工作角色 | 业务项目 | 项目代码 | 主要评价内容 | 数据质量评价内容

四步走（每一步都是被前面的坑逼出来的，别退回去）：

【一】行位置：整页 OCR 的「项目代码」列当中心锚点，行边界取相邻代码的**中点**。
  试过用表格横线定行边界，失效——扫描件横线断续，p30/p54 一条检不出，
  p11 又把文字行误检成横线。
  ⚠️ 不能说「代码与正文同为顶对齐」：合并单元格里代码是**垂直居中**的，
  正文是顶对齐（实测 p13 上 01.02.3 的代码 y=115，而它那行的正文从 y=96 起）。
  早期用「代码 y-8 当行上界」，结果每条指标都被切走后半段给下一级、
  自己又混进上一级的尾巴（01.01.5 开头是「及合理用药预警…」这种半句）。
  改取相邻代码 y 的中点后，误差从「半行」降到「偶尔一行」。

【二】行代码：整页 OCR 的代码串不可信（`01.01.8` 被读成 `01.08.1`，数字顺序错乱），
  改用 tools/ocr_std2025_codes.py 单独按 600dpi 窄条识别代码列，两遍结果按 y 配对；
  两遍行数不一致时（实测仅 p38/p49 各差 1 行）按 y 就近一对一。

【三】代码修复：以「同一项目级别递增，满 8 级进下一项目」为不变量纠正个别乱码
  （`00.24.0`、`04.07.0` 这类）。首行级别就不是 1 的不硬改，记入 anomalies。

【四】名称：角色/业务项目是跨行合并单元格且会折行，按代码前 4 位聚合碎片，
  用最短公共超串装配（「门急」+「诊医」+「师」→「门急诊医师」）。
  合并单元格最后一行常被 OCR 整行漏掉，故对已核对原图的名称用 NAME_FIX_* 校正，
  依据见 data/std2025_src/montage_names.jpg、montage_roles*.jpg。

【五】正文清洗：扫描件在每个折行末尾会多出「，，、、」这类标点噪声
  （实测「十八反十九畏中医禁 ，，、、 忌证」= 原文「十八反十九畏中医禁忌证」），
  连续 ≥2 个标点一律删掉即可原样还原；「（D」「（I）」这类序号误识按小表回正。
  跨页续行（上一页最后一行的尾巴落在下一页第一个代码之上）整行搬到上一行，
  这样「本条指标」与「上一条的尾巴」不会混在一起。

输出：
  rules/standard_2025_items.json   逐行指标（规则引擎与报告消费）
  data/std2025_src/items_check.txt 人工抽检
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT, "data", "std2025_src")
PAGES = os.path.join(SRC_DIR, "pages")
CODES = os.path.join(SRC_DIR, "codes")
OUT = os.path.join(ROOT, "rules", "standard_2025_items.json")

COLS = [("no", 40, 92), ("role", 92, 132), ("project", 132, 182),
        ("code", 182, 230), ("content", 230, 567), ("dq", 567, 900)]

HEADER_TOKENS = {"项目", "序号", "工作", "角色", "业务", "代码", "项目代码",
                 "主要评价内容", "数据质量评价内容", "工作角色", "业务项目"}

NAME_FIX_PROJ = {
    "0102": "病房检验检查申请", "0201": "患者管理与评估", "0202": "医嘱执行",
    "0204": "护理质控", "0301": "处方书写", "0401": "医疗质控", "0403": "不良事件",
    "0404": "感控管理", "0503": "检查报告", "0504": "检查图像", "0603": "报告生成",
    "0704": "监护数据", "1002": "电子认证与签名", "1102": "网络与数据安全管理体系",
    "0602": "检验结果记录", "0701": "一般治疗记录", "0702": "手术治疗记录",
    "1201": "医疗质量指标",
}
NAME_FIX_ROLE = {"02": "护理", "03": "门急诊医师", "06": "检验处理",
                 "07": "治疗记录", "12": "信息整合"}


def colof(x: float) -> str:
    for name, lo, hi in COLS:
        if lo <= x < hi:
            return name
    return "?"


def load_page(no: int) -> dict | None:
    p = os.path.join(PAGES, f"p{no:02d}.json")
    if not os.path.exists(p):
        return None
    return json.load(open(p, encoding="utf-8"))


def cluster_lines(words: list[dict], tol: float = 6.0) -> list[list[dict]]:
    out: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["y0"], w["x0"])):
        if out and abs(out[-1][0]["y0"] - w["y0"]) <= tol:
            out[-1].append(w)
        else:
            out.append([w])
    for ln in out:
        ln.sort(key=lambda w: w["x0"])
    return out


def join_words(ws: list[dict]) -> str:
    s = ""
    for w in ws:
        t = w["t"]
        if not t:
            continue
        if s and s[-1].isascii() and s[-1].isalnum() and t[0].isascii() and t[0].isalnum():
            s += " "
        s += t
    return s


def cell_lines(words: list[dict]) -> list[str]:
    return [join_words(ln).strip() for ln in cluster_lines(words) if join_words(ln).strip()]


def cell_text(words: list[dict]) -> str:
    return clean_text(" ".join(cell_lines(words)))


# 折行处多出来的标点噪声：连续 2 个以上一定不是原文，删掉才能还原被切断的字
_PUNCT_RUN = re.compile(r"[，,、；;]{2,}")
# 序号被读错的小表（只收已核对的几种，别乱加）
_NUM_FIX = (("（D", "（4）"), ("（I）", "（1）"), ("（I)", "（1）"),
            ("（l）", "（1）"), ("（l)", "（1）"), ("（i)", "（1）"))
_MARK_RE = re.compile(r"^[（(]")
# 页脚页码：正文列 x 范围内也会扫到，混入就变成「01.02.2 = 12」
_PAGENO_RE = re.compile(r"^\d{1,3}$")
# 每一级指标都从「（1）」开始，这是最可靠的切分信号（比几何更准）
_MARK1_RE = re.compile(r"^[（(]\s*[1lI|一]\s*[)）]")


def _cy(ln: list[dict]) -> float:
    """行中心：倾斜扫描下行内各词 y0 有差异，用均值才是稳定的行位置。"""
    return sum(w["y0"] for w in ln) / max(1, len(ln))


def snap(y: float, starts: list[float], win: float = 30.0) -> float:
    """行边界吸附到最近的「（1）」行起点；离得远就保持中点。"""
    cand = [s for s in starts if abs(s - y) <= win]
    return min(cand, key=lambda s: abs(s - y)) if cand else y


def clean_text(s: str) -> str:
    """去空白 → 回正序号 → 删标点噪声。中文正文不需要空格，全去更便于比对。"""
    s = re.sub(r"\s+", "", s or "")
    for a, b in _NUM_FIX:
        s = s.replace(a, b)
    return _PUNCT_RUN.sub("", s)


def assemble(frags: list[str]) -> str:
    """最短公共超串：按出现顺序贪心合并相邻重叠。"""
    out = ""
    for f in frags:
        f = f.strip()
        if not f or f in out:
            continue
        if not out:
            out = f
            continue
        best = 0
        for k in range(min(len(out), len(f)), 0, -1):
            if out.endswith(f[:k]):
                best = k
                break
        out += f[best:]
    return out


def digits(raw: str) -> str:
    t = (raw.replace("O", "0").replace("o", "0").replace("I", "1")
         .replace("l", "1").replace("|", "1"))
    return re.sub(r"[^0-9]", "", t)


def anchors_of(no: int) -> tuple[list[list[dict]], list[dict]]:
    d = load_page(no)
    if not d or d.get("rotate") != 0:
        return [], []
    words = [w for w in d["words"] if w["t"].strip()]
    cand = [w for w in words if colof(w["x0"]) == "code" and len(digits(w["t"])) >= 2]
    cand.sort(key=lambda w: w["y0"])
    groups: list[list[dict]] = []
    for w in cand:
        if groups and abs(groups[-1][0]["y0"] - w["y0"]) <= 10:
            groups[-1].append(w)
        else:
            groups.append([w])
    return groups, words


def codes_of(no: int) -> list[dict]:
    p = os.path.join(CODES, f"p{no:02d}.json")
    if not os.path.exists(p):
        return []
    data = json.load(open(p, encoding="utf-8"))
    return data.get("codes", []) if isinstance(data, dict) else data


def pair(groups: list[list[dict]], codes: list[dict]) -> list[tuple[float, str]]:
    """把代码与锚点按 y 顺序对齐，返回 (anchor_y, code or "")。

    两遍行数一致时直接按顺序配对；不一致时**不能用「就近吸附」**——会抢走下一行的代码，
    把缺行错位（实测 p38 少 1 个代码，就近吸附后整个 07.01 项目错位成 2~8 级）。
    改为指针式顺序对齐：y 差在容差内才算配到，否则当前锚点留空，交给 repair 补级别。
    """
    ys = [min(w["y0"] for w in g) for g in groups]
    if len(codes) == len(ys):
        return [(y, c["code"]) for y, c in zip(ys, codes)]
    out: list[tuple[float, str]] = []
    j = 0
    for y in ys:
        while j < len(codes) and codes[j]["y"] < y - 6:
            j += 1        # 这个代码对应的锚点没检出来，跳过
        if j < len(codes) and abs(codes[j]["y"] - y) <= 6:
            out.append((y, codes[j]["code"]))
            j += 1
        else:
            out.append((y, ""))
    return out


def _parse(code: str) -> tuple[int, int, int] | None:
    """解析代码；不可能的值（角色号 00/超 12、项目号超 08）一律视为乱码。

    实测乱码形如 `00.24.0`、`04.07.0`——若不拦，会被当成「没出现过的新项目」切出新块，
    跑出 42 个项目、还带空名字（第二版就是这样）。
    """
    if not code or len(code) < 5:
        return None
    try:
        r, p, lv = int(code[:2]), int(code[3:5]), int(code[-1])
    except ValueError:
        return None
    if not (1 <= r <= 12 and 1 <= p <= 8 and 1 <= lv <= 8):
        return None
    return r, p, lv


def assign(seq: list[tuple[int, float, str]]
           ) -> tuple[list[tuple[int, float, str, int]], list[dict]]:
    """把槽位还原成 (页码, y, 代码, 级别)。

    **以印刷码为准，不强制级别连续。**
    原图核对（data/std2025_src/p14_codes.png）证实：源文件本身就跳号——
    p14 上印的是 `01.03.1 / 01.03.3 / 01.03.4 / 01.03.5 / 01.03.6`，**没有 01.03.2**。
    2025 版并非每个项目都从 1 级起、也不是每级都有内容
    （另有 8 个项目直接从 2 级或 3 级起，如 09.02、12.01、10.01）。

    所以只处理两类坏码，其余一律照抄：
      · 识别不出/不可能的值（`00.24.0`、`04.07.0`）→ 沿用当前项目、级别取上一行 +1；
      · 该行代码整格没识别出来 → 同上。
    曾经试过「块内从首行级别顺延」，会把跳跃的源文件强行填平，反而把后面所有行的级别整体挪位；
    试过「满 8 级进下一项目」，在角色边界造出不存在的 06.04。两种都别退回去。
    """
    out: list[tuple[int, float, str, int]] = []
    anomalies: list[dict] = []
    cur_prefix = None
    cur_lv = 0
    for i, (page_no, y, code) in enumerate(seq):
        pc = _parse(code)
        if pc:
            r, p, lv = pc
            prefix = f"{r:02d}.{p:02d}"
            if prefix == cur_prefix and lv != cur_lv + 1 and lv > cur_lv:
                anomalies.append({"page": page_no, "y": y, "code": code,
                                  "why": f"源文件级别跳跃（{cur_lv}→{lv}）"})
            cur_prefix, cur_lv = prefix, lv
        else:
            if cur_prefix is None:
                cur_prefix, cur_lv = "01.01", 0
            if cur_lv >= 8:
                # 本项目已到 8 级，本行应属下一个项目：用后面那个有效码回推
                nxt = next((_parse(seq[j][2]) for j in range(i + 1, len(seq))
                            if _parse(seq[j][2])), None)
                if nxt and f"{nxt[0]:02d}.{nxt[1]:02d}" != cur_prefix:
                    cur_prefix, cur_lv = f"{nxt[0]:02d}.{nxt[1]:02d}", max(1, nxt[2] - 1)
                else:
                    cur_lv = 8
            else:
                cur_lv += 1
            anomalies.append({"page": page_no, "y": y, "code": code,
                              "fixed_to": f"{cur_prefix}.{cur_lv}",
                              "why": "代码未识别，按上一行 +1 补"})
        out.append((page_no, y, f"{cur_prefix}.{cur_lv}", cur_lv))
    return out, anomalies


def main():
    table_pages = [n for n in range(11, 55) if (load_page(n) or {}).get("rotate") == 0]

    rows: list[dict] = []
    role_frags: dict[str, list[str]] = defaultdict(list)
    proj_frags: dict[str, list[str]] = defaultdict(list)
    page_anchors: dict[int, tuple] = {}
    seq: list[tuple[int, float, str]] = []

    for page_no in table_pages:
        groups, words = anchors_of(page_no)
        if not groups:
            continue
        prs = pair(groups, codes_of(page_no))
        page_anchors[page_no] = (prs, words)
        for y, code in prs:
            seq.append((page_no, y, code))

    # 全书一次性修码（见 assign 的注释：逐页修会把每页首行打成 1 级）
    fixed, anomalies = assign(seq)

    cur_page = None
    for page_no, y, code, lv in fixed:
        if page_no != cur_page:
            cur_page = page_no
            prs, words = page_anchors[page_no]
            ys = [yy for yy, _c in prs]
            # 行边界 = 相邻两个代码 y 的中点（代码在合并单元格内垂直居中）
            mids = [(ys[i] + ys[i + 1]) / 2 for i in range(len(ys) - 1)]
            cw = [w for w in words if colof(w["x0"]) == "content"
                  and w["t"].strip() not in HEADER_TOKENS]
            # 容差放到 9pt：倾斜扫描下同一行的词 y0 能差 6~8pt，用 6pt 会把一行劈两半
            clines = [ln for ln in cluster_lines(cw, tol=9.0)
                      if not _PAGENO_RE.match(join_words(ln).strip())]
            # 再吸附到「（1）」行起点：几何只能到「误差一行内」，序号能定到行
            # ⚠️ 必须用行**中心**（词 y0 均值）而不是行内最上词的 y0：
            # 扫描有倾斜，最上词可能在某些行是右侧的字。基准不一致会让每行把自己的
            # 「（1）」推给下一行（实测 01.02.3~7 全部缺首项、多出下一级的首项）。
            marks = [_cy(ln) for ln in clines
                     if _MARK1_RE.match(join_words(ln).strip())]
            bounds, prev = [], 0.0
            for m in mids:
                b = max(prev + 1, snap(m, marks))
                bounds.append(b)
                prev = b
            # 按**整行**归属，不按词：扫描件有轻微倾斜，同一行的词 y0 能差 3~5pt，
            # 按词切会把一行劈成两半（实测出现「…包括标本部位注意」+「（1：事项适应症…」）
            dlines = cluster_lines([w for w in words if colof(w["x0"]) == "dq"],
                                   tol=9.0)
        try:
            idx = ys.index(y)
        except ValueError:
            continue
        lo = 84 if idx == 0 else bounds[idx - 1]
        hi = bounds[idx] if idx < len(bounds) else 10_000

        def pick(lines):
            out = []
            for ln in lines:
                if lo <= _cy(ln) < hi:
                    out.append(ln)
            out.sort(key=lambda ln: ln[0]["y0"])
            return [t for t in (join_words(ln).strip() for ln in out) if t]

        # 该表每页重复表头，且个别页表头被扫描下移到 y>=84，故所有行带都剔表头词
        band = [w for w in words if lo <= w["y0"] < hi
                and w["t"].strip() not in HEADER_TOKENS]
        cells: dict[str, list[dict]] = defaultdict(list)
        for w in band:
            cells[colof(w["x0"])].append(w)

        r_frag = "".join(cell_lines(cells["role"]))
        p_frag = "".join(cell_lines(cells["project"]))
        if r_frag:
            role_frags[code[:2]].append(r_frag)
        if p_frag:
            proj_frags[code[:5]].append(p_frag)

        rows.append({"page": page_no, "code": code, "level": lv,
                     "lines": [t for t in pick(clines)
                               if t not in HEADER_TOKENS],
                     "dq": clean_text("".join(pick(dlines)))})

    # 跨页/跨行续行搬迁：本行首行没有「（n）」序号、而第二行有 ⇒ 首行是上一行的尾巴
    moved = 0
    for i in range(1, len(rows)):
        ln = rows[i]["lines"]
        if len(ln) >= 2 and not _MARK_RE.match(ln[0]) and _MARK_RE.match(ln[1]):
            rows[i - 1]["lines"].append(ln.pop(0))
            moved += 1
    for r in rows:
        r["content"] = clean_text("".join(r.pop("lines")))

    roles = {k: assemble(v) for k, v in role_frags.items()}
    projs = {k: assemble(v) for k, v in proj_frags.items()}
    roles.update(NAME_FIX_ROLE)
    projs.update({f"{k[:2]}.{k[2:4]}": v for k, v in NAME_FIX_PROJ.items()})

    for r in rows:
        r["role_no"] = r["code"][:2]
        r["role"] = roles.get(r["code"][:2], "")
        r["project"] = projs.get(r["code"][:5], "")

    per: dict[tuple[str, str], list[int]] = defaultdict(list)
    for r in rows:
        per[(r["role_no"], r["project"])].append(r["level"])
    dup = [k for k, v in Counter(r["code"] for r in rows).items() if v > 1]
    short = {k: sorted(v) for k, v in per.items()
             if sorted(v) != list(range(1, len(v) + 1))}

    print(f"表格页 {len(table_pages)} 页 / 行 {len(rows)} 条 / 续行搬迁 {moved} 处")
    print(f"角色 {len({r['role'] for r in rows})} 个 / 业务项目 {len(per)} 个")
    print(f"重复代码 {len(dup)} 个 {dup[:6]}")
    print(f"级别不完整的项目 {len(short)} 个")
    for k, v in list(short.items())[:8]:
        print("   ", k, v)
    print(f"代码修复 {sum(1 for a in anomalies if 'fixed_to' in a)} 处 / "
          f"起始级别异常 {sum(1 for a in anomalies if 'why' in a)} 处")
    print("角色：", "、".join(f"{k}{v}" for k, v in sorted(roles.items())))
    print("级别分布：", dict(sorted(Counter(r["level"] for r in rows).items())))

    payload = {
        "source": "国家卫生健康委医政司《智慧医疗分级评价方法及标准（2025版）》附表"
                  "（国卫医资源便函〔2025〕13号，2025-01-16）",
        "extractor": "tools/parse_std2025_table.py（整页OCR定行 + 窄条600dpi定码）",
        "note": "内容由扫描件 OCR 还原，个别字可能存在识别误差；每条保留原页码便于复核",
        "counts": {"rows": len(rows), "roles": len(roles), "projects": len(per),
                   "by_level": dict(sorted(Counter(r["level"] for r in rows).items()))},
        "roles": [{"no": k, "name": roles[k]} for k in sorted(roles)],
        "anomalies": anomalies,
        "items": [{"code": r["code"], "role_no": r["role_no"], "role": r["role"],
                   "project": r["project"], "level": r["level"],
                   "content": r["content"], "dq": r["dq"], "page": r["page"]}
                  for r in rows],
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print("→", OUT)

    chk = os.path.join(SRC_DIR, "items_check.txt")
    with open(chk, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(f"[p{r['page']}] {r['code']} | {r['role']} | {r['project']}\n"
                    f"   内容: {r['content']}\n   质量: {r['dq']}\n")
    print("→", chk)


if __name__ == "__main__":
    main()
