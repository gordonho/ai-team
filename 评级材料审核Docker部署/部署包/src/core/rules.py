# -*- coding: utf-8 -*-
"""规则引擎：把电子病历评级实证材料的规范落成可判定规则。

规则族：
  A 材料组织   B 三段式结构   C 截图合规
  D 数据一致性 E 覆盖与闭环   F 提交前自查
每条命中都带证据锚点（文件 + 页码 + 区域 + 原文摘录）。
"""
from __future__ import annotations

import os
import re
from collections import defaultdict
from typing import Iterable, Optional

from .models import (BLOCKER, INFO, WARN, Doc, Evidence, Finding, KIND_BASIC,
                     KIND_OPTION, KIND_QUALITY, Page)
from . import std2025, std4s

# ---------------------------------------------------------------- 默认配置
DEFAULT_CFG = {
    "max_pages_per_volume": 600,
    "min_stat_days": 30,
    "fullscreen_w_ratio": 0.75,     # 已废弃（占宽小归 C8），保留键以兼容旧配置
    "max_aspect": 4.0,
    "min_aspect": 0.33,             # 手机竖屏 486/1080 ≈ 0.45，下限必须低于它
    "min_image_width_px": 700,
    "min_toc_entries": 5,
    "max_evidence": 8,
    "test_account_words": ["test", "TEST", "Test", "测试", "演示", "demo", "Demo",
                           "样例", "试用", "测试患者", "测试科室", "测试医生",
                           "测试账号", "admin", "张三", "李四", "王五", "11010119900101"],
    "env_words": ["localhost", "127.0.0.1", "http://", "https://", "C:\\Users",
                  "桌面", "任务栏", "Chrome", "Microsoft Edge", "Microsoft Word",
                  "无标题", "未命名", "开发者工具", "DevTools", "console"],
    "hospital_keywords": ["医院", "卫生院", "医疗中心", "医学中心", "保健院"],
    "share_departments": ["医务科", "护理部", "病案室", "质控科", "院感科", "门诊部", "信息科", "药学部"],
    "closed_loop_words": ["接收", "处置", "处理", "通知", "记录", "回签", "追踪"],
    "draft_words": ["草稿", "待补充", "TODO", "待完善", "样张", "示例数据", "内部审核稿"],
    "empty_value_marks": ["—", "--", "－", "未开展", "/"],
}

CLAUSE_HEAD_RE = re.compile(r"^\s*(\d{1,2}(?:[.．]\d{1,2}){1,3})[\s、.．:：]*(.{0,40})$")
DATE_RE = re.compile(r"(20\d{2})[-/年.](\d{1,2})[-/月.](\d{1,2})")
TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):[0-5]\d\b")
# OCR 可能少认一位，放宽到 16-18 位；含“单号/编号”的行会被排除
IDCARD_RE = re.compile(r"(?<!\d)\d{16,18}[\dXx]?(?!\d)")
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
APPLY_NO_RE = re.compile(r"(申请单号|申请号|申请编号|申请ID|申请流水号)[:：\s]*([A-Za-z0-9\-]{6,})")
REPORT_NO_RE = re.compile(r"(报告单号|报告号|报告编号|报告ID|条码号)[:：\s]*([A-Za-z0-9\-]{6,})")
MRN_RE = re.compile(r"(病案号|住院号|门诊号|患者ID|病人ID|就诊号)[:：\s]*([A-Za-z0-9\-]{4,})")
# 患者姓名：C5 只认身份证、C5b 只认手机号，姓名此前**没有任何判据**，
# 截图上「姓名：张伟」原样露出也不会报。这里只认带标签的字段值，
# 不做无标签的「张三」猜测（说明文字里的作者名、医生名不该算患者隐私）。
NAME_LABEL_RE = re.compile(r"(患者姓名|病人姓名|患者名|病人名|姓名)\s*[:：.．、,]?\s*")
# 遮蔽形态：张*、张**、张某某、*某某、张X。
# 注意 OCR 会把遮蔽用的「*」「■」读成汉字：实测「刘**」→「刘一」、「符**」→「符艹」、
# 「章▮▮」→「章 0」。这些残字必须按遮蔽处理，否则打码页会被误报成未脱敏。
_NAME_MASK_RE = re.compile(r"[*＊×xX○●〇□■？?凵冂匚艹亠丶丿乀乚囗一二三十]|某")
# 名字后面紧跟的字段名/分隔符，用它把「王小明性别男」切成「王小明」
_NAME_BOUND = re.compile(
    r"([\u4e00-\u9fa5]{2,4}?)(?=$|[\s:：,，.。、;；/|]"
    r"|性别|年龄|科室|病区|床号|床位|住院|门诊|急诊|日期|时间|电话|手机"
    r"|身份|证件|医保|费用|医生|医师|护士|操作|状态|类型|级别|来源|备注"
    r"|[男女]|性|岁)")
# 「医生姓名/员工姓名」不是患者隐私，标签前面带这些词的一律跳过
_NAME_OTHER_PERSON = ("医生", "医师", "护士", "操作员", "操作人", "录入", "修改人",
                      "申请人", "申请医生", "开单", "送检", "审核", "技师", "药师",
                      "报告人", "联系人", "家属", "员工", "职工", "创建人", "填报人")
# 百家姓（单姓）：用来挡 OCR 噪声——「悯份」「弓以」「床号」这类不可能出现在姓名栏
_COMMON_SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水"
    "窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕"
    "郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏"
    "成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆"
    "高夏蔡田樊胡凌霍虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉"
    "钮龚程嵇邢滑裴陆荣翁荀羊惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴牧隗山谷车侯"
    "宓蓬全郗班仰秋仲伊宫宁仇栾暴甘厉戎祖武符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲"
    "邰从鄂索咸籍赖卓蔺屠蒙池乔阴胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍桑桂濮牛"
    "寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步"
    "都耿满弘匡国文寇广禄阙东欧沃利蔚越隆师巩聂晁勾融冷辛阚那简饶空曾沙鞠须丰巢关"
    "蒯相查后荆红游竺权盖益桓公"
)
_COMPOUND_SURNAMES = ("欧阳", "司马", "上官", "诸葛", "东方", "皇甫", "尉迟", "公孙",
                      "慕容", "司徒", "夏侯", "令狐", "宇文", "长孙", "钟离", "轩辕",
                      "闻人", "澹台", "公冶", "申屠", "太史", "端木", "独孤", "南宫",
                      "万俟", "赫连", "宗政", "濮阳", "太叔", "仲孙", "鲜于", "司空")

# 标签后面接的常见界面词，不是人名（「姓名查询」「姓名列表」这类表头/菜单）
_NAME_NOT_PERSON = {
    "查询", "列表", "管理", "信息", "显示", "输入", "检索", "录入", "修改", "维护",
    "统计", "编号", "为空", "必填", "按钮", "菜单", "保存", "打印", "导出", "搜索",
    "筛选", "排序", "详情", "患者", "病人", "姓名", "性别", "年龄", "科室", "主索引",
    "测试", "演示", "样例", "就诊", "登记", "绑定", "添加", "新建",
}


def _is_person_name(name: str) -> bool:
    """姓氏白名单：用来挡 OCR 残字（悯份/弓以/床号 不是人名）。"""
    return name[:2] in _COMPOUND_SURNAMES or name[0] in _COMMON_SURNAMES


def _masked_by_ink(line, name: str) -> bool:
    """打码块被 OCR 读成汉字时，用像素兜底：灰块没有黑色墨迹。

    `name` 每个字都必须在同一行里找到 ink 值且全部 < 0.03（几乎无黑像素）。
    真实文字（含浅色截图）至少有一个字有笔画，不会被误判成已打码。
    """
    if line is None or not getattr(line, "words", None):
        return False
    per: dict[str, float] = {}
    for w in line.words:
        if len(w.text) == 1 and w.ink >= 0:
            per.setdefault(w.text, w.ink)
    inks = [per.get(ch) for ch in name]
    if any(v is None for v in inks):
        return False
    return max(inks) < 0.03


def patient_names_in(text: str, line=None) -> list[str]:
    """从一行 OCR/文字层里取「未遮蔽的患者姓名」。

    只认「姓名：X」这类带标签的字段值，且名字必须是 2—4 个连续汉字：
      · 「姓名：张」/「姓名：张*」/「姓名：张某某」 —— 已脱敏，不算
      · 「姓名：张伟」/「姓名：欧阳娜娜」 —— 未脱敏，算
    单字（OCR 常把 `张**` 读成 `张」`）一律按已脱敏处理，宁可漏报不误报。
    「医生姓名」「操作员姓名」前面有角色词，属于医护署名而非患者隐私，跳过。
    """
    out = []
    for m in NAME_LABEL_RE.finditer(text):
        ctx_before = text[max(0, m.start() - 8):m.start()]
        if any(w in ctx_before for w in _NAME_OTHER_PERSON):
            continue
        tail = text[m.end():]
        mm = _NAME_BOUND.match(tail)
        if not mm:
            continue
        name = mm.group(1)
        after = tail[len(name):len(name) + 2]
        if _NAME_MASK_RE.search(name) or _NAME_MASK_RE.search(after):
            continue
        if name in _NAME_NOT_PERSON or not _is_person_name(name):
            continue
        if _masked_by_ink(line, name):
            continue
        out.append(name)
    return out

PRICE_RE = re.compile(r"^([\u4e00-\u9fa5A-Za-z0-9（）()\-]{2,16})\s+[¥￥]?(\d{1,6}\.\d{2})\s*$")
RANGE_RE = re.compile(r"([\u4e00-\u9fa5A-Za-z0-9\-]{2,12})\s*[:：]?\s*([\d.]+)\s*[-~～—]\s*([\d.]+)")


def _cfg(overrides: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_CFG)
    if overrides:
        for k, v in overrides.items():
            if v is not None:
                cfg[k] = v
    return cfg


def load_cfg(path: str) -> dict:
    if not path or not os.path.exists(path):
        return dict(DEFAULT_CFG)
    try:
        import yaml
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return _cfg(data)
    except Exception:
        return dict(DEFAULT_CFG)


def _ev(doc: Doc, page: Page, bbox=None, snippet: str = "", note: str = "") -> Evidence:
    snip = (snippet or "").strip()
    return Evidence(doc=doc.name, page=page.index, bbox=bbox,
                    snippet=snip[:160], note=note)


def _hit_lines(doc: Doc, pages: Iterable[Page], pattern, limit: int = 40):
    rx = re.compile(pattern) if isinstance(pattern, str) else pattern
    out = []
    for p in pages:
        for ln in p.lines:
            if rx.search(ln.text):
                out.append((p, ln))
                if len(out) >= limit:
                    return out
    return out


# ---------------------------------------------------------------- A 材料组织
def rule_a_volumes(ctx) -> list[Finding]:
    docs: list[Doc] = ctx["docs"]
    scope = (ctx.get("coverage") or {}).get("scope") or "both"
    found = {k: [d for d in docs if d.kind == k] for k in (KIND_BASIC, KIND_OPTION, KIND_QUALITY)}
    missing = [k for k, v in found.items() if not v]
    out = []
    if missing and scope == "option":
        # 仅选择项口径：其他分册没提交是"本次评价范围"问题，不是材料缺件，
        # 否则会把选择项分册的质量评价整个压死。
        out.append(Finding(
            code="A1", title="本次按选择项口径评价", severity=INFO,
            message=f"未提交分册：{'、'.join(missing)}；本次只对选择项分册做评价，"
                    f"其余分册缺件不计入结论",
            advice="正式报送仍需补齐基本项、选择项、数据质量三个独立分册；"
                   "本结论仅代表选择项分册的材料质量。",
            count=len(missing)))
    elif missing:
        out.append(Finding(
            code="A1", title="三个独立分册是否齐全", severity=BLOCKER,
            message=f"缺少独立分册：{'、'.join(missing)}（应分为基本项、选择项、数据质量三个独立 PDF）",
            advice="按“基本项 / 选择项 / 数据质量”拆成三个独立 PDF，各自含封面与目录后再提交。",
            count=len(missing)))
    dup = [k for k, v in found.items() if len(v) > 1]
    if dup:
        out.append(Finding(code="A1b", title="分册重复", severity=WARN,
                           message=f"同一分册存在多个文件：{'、'.join(dup)}，易被判为材料混乱",
                           advice="每个分册只提交一份最终版，历史版本移出报送目录。",
                           count=len(dup)))
    return out


def rule_a_pages(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    for d in ctx["docs"]:
        limit = cfg["max_pages_per_volume"]
        if d.page_count > limit:
            out.append(Finding(
                code="A2", title="单册页数上限", severity=BLOCKER,
                message=f"{d.name} 共 {d.page_count} 页，超过 {limit} 页上限（超页视为不合格）",
                advice="精简重复截图、合并同类条款截图；必要时把非关键选择项移出基本项分册。",
                evidence=[_ev(d, d.pages[0], note=f"共 {d.page_count} 页")],
                count=d.page_count - limit))
    return out


def rule_a_cover(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    # 智慧服务（4S）材料没有「分册」概念，封面要素也不同——
    # 拿「电子病历项目名称/分册名称」去要求它，是纯粹的口径错配
    is_4s = ((ctx.get("stats") or {}).get("standard") == "4s")
    for d in ctx["docs"]:
        cover = "".join(p.flat for p in d.pages[:1])
        lacks = []
        if not any(k in cover for k in cfg["hospital_keywords"]):
            lacks.append("医院/单位名称")
        if is_4s:
            if not any(k in cover for k in ("智慧服务", "分级评估")):
                lacks.append("“智慧服务”评估体系名称")
            if not re.search(r"[0-9一二三四五]\s*级", cover):
                lacks.append("申报等级")
        else:
            if "电子病历" not in cover:
                lacks.append("“电子病历”项目名称")
            if not any(k in cover for k in (KIND_BASIC, KIND_OPTION, KIND_QUALITY)):
                lacks.append("分册名称")
        if not (DATE_RE.search(cover) or "20" in cover and "年" in cover):
            lacks.append("版本或编制日期")
        if lacks:
            out.append(Finding(
                code="A3", title="封面必备要素", severity=WARN if len(lacks) < 3 else BLOCKER,
                message=f"{d.name} 封面缺少：{'、'.join(lacks)}",
                advice=("封面需含医院全称、评估体系名称、申报等级、编制日期与版本号，"
                        "便于专家定位材料归属。" if is_4s else
                        "封面需含医院全称、项目名称、分册名称、编制日期与版本号，便于专家定位材料归属。"),
                evidence=[_ev(d, d.pages[0], note="封面页")] if d.pages else [],
                count=len(lacks)))
    return out


def rule_a_toc(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    for d in ctx["docs"]:
        n = len(d.toc)
        if n == 0:
            out.append(Finding(
                code="A4", title="目录可跳转（PDF 书签）", severity=BLOCKER,
                message=f"{d.name} 无 PDF 书签，目录无法跳转",
                advice="用 Word 标题样式生成目录后“另存为 PDF”，或在 Acrobat 中补建书签树，确保点击目录项可跳到正文对应页。",
                evidence=[_ev(d, d.pages[0])] if d.pages else []))
        elif n < cfg["min_toc_entries"]:
            out.append(Finding(
                code="A5", title="目录颗粒度", severity=WARN,
                message=f"{d.name} 仅 {n} 条书签，条款级目录缺失，专家难以按条款检索",
                advice="书签应至少细化到条款级（每条基本项/选择项一个书签）。"))
        bad = [(lv, t, pg) for lv, t, pg in d.toc if pg < 1 or pg > d.page_count]
        if bad:
            out.append(Finding(
                code="A6", title="书签页码越界", severity=WARN,
                message=f"{d.name} 有 {len(bad)} 条书签指向不存在的页码",
                advice="重新生成目录，确保书签页码与正文实际页码一致。",
                evidence=[_ev(d, d.pages[0], note=f"如「{bad[0][1]}」→ 第 {bad[0][2]} 页")],
                count=len(bad)))
    return out


def _is_toc_page(p: Page) -> bool:
    flat = p.flat
    if "目录" not in flat:
        return False
    return flat.count("…") >= 2 or flat.count("⋯") >= 2 or flat.count("第") >= 2


def build_blocks(doc: Doc) -> list[dict]:
    """按条款号标题切分正文块。

    排除两类假标题：
      · 目录页上的“3.1 病房医嘱处理 …… 第 3 页”
      · 参考范围等数值区间 “3.5-5.3” / “130~175”
    """
    blocks: list[dict] = []
    cur = None
    for p in doc.pages:
        if _is_toc_page(p):
            continue
        for ln in p.lines:
            t = ln.text.strip()
            m = CLAUSE_HEAD_RE.match(t)
            if not m:
                continue
            code = m.group(1).replace("．", ".")
            title = m.group(2).strip()
            if len(code) < 3:
                continue
            rest = t[m.end(1):m.end(1) + 1]
            if rest in ("-", "~", "～", "—", "–"):      # 数值区间，不是条款号
                continue
            if "第" in t and "页" in t:                  # 目录行
                continue
            if len(t) > 46:                              # 正文长句，不是标题
                continue
            if len(re.findall(r"[\u4e00-\u9fa5]", title)) < 2:
                continue
            if cur:
                cur["end_page"] = p.index
                blocks.append(cur)
            cur = {"code": code, "title": title, "start_page": p.index,
                   "end_page": p.index, "bbox": ln.bbox, "doc": doc.name}
    if cur:
        cur["end_page"] = doc.page_count
        blocks.append(cur)
    # 同一页重复出现的同号标题（封面/分节页）只保留第一个
    seen, out = set(), []
    for b in blocks:
        key = (b["code"], b["start_page"])
        if key in seen:
            continue
        seen.add(key)
        out.append(b)
    return out


def _block_text(doc: Doc, b: dict) -> str:
    return "".join(doc.page(i).flat for i in range(b["start_page"], b["end_page"] + 1)
                   if doc.page(i))


def _block_images(doc: Doc, b: dict) -> int:
    return sum(len(doc.page(i).images) for i in range(b["start_page"], b["end_page"] + 1)
               if doc.page(i))


# ---------------------------------------------------------------- B 三段式结构
def rule_b_structure(ctx) -> list[Finding]:
    out = []
    total_blocks = 0
    for d in ctx["docs"]:
        blocks = build_blocks(d)
        total_blocks += len(blocks)
        if not blocks:
            continue
        no_impl, no_shot, no_img = [], [], []
        for b in blocks:
            text = _block_text(d, b)
            if not any(k in text for k in ("实现", "说明", "功能", "操作", "步骤")):
                no_impl.append(b)
            if "截图" not in text:
                no_shot.append(b)
            if _block_images(d, b) == 0:
                no_img.append(b)

        def pack(items, code, title, sev, msg, advice):
            if not items:
                return
            evs = [_ev(d, d.page(b["start_page"]), bbox=b.get("bbox"),
                       snippet=f"{b['code']} {b['title']}", note=f"P{b['start_page']}-P{b['end_page']}")
                   for b in items[:ctx["cfg"]["max_evidence"]]]
            out.append(Finding(code=code, title=title, severity=sev,
                               message=f"{d.name}：{msg}（{len(items)}/{len(blocks)} 个条款）",
                               advice=advice, evidence=evs, count=len(items)))

        pack(no_impl, "B1", "缺少“实现方式说明”", WARN,
             "条款块内未见实现方式说明",
             "每个条款按「标准条款 → 实现方式说明 → 截图说明」三段式组织；实现说明要写清系统功能路径与操作角色。")
        pack(no_shot, "B2", "缺少“截图说明”", WARN,
             "条款块内未见截图说明",
             "每张截图配一句说明：截的是哪个界面、哪个角色、验证了条款的哪一句要求。")
        # 无截图的条款占比决定严重度：个别条款漏图不该按"必改"一次性扣满，
        # 整册大面积没图才是真不合格。
        share = len(no_img) / max(1, len(blocks))
        sev_no_img = BLOCKER if share >= 0.5 else (WARN if share >= 0.15 else INFO)
        pack(no_img, "B3", "条款块内无截图", sev_no_img,
             "条款块内没有任何截图",
             "每个条款至少一张真实生产环境截图；确实不涉及的条款，应在说明中写明“本院不涉及”及理由。")
    ctx["stats"]["blocks"] = total_blocks
    if total_blocks == 0:
        out.append(Finding(
            code="B0", title="未识别到条款结构", severity=INFO,
            message="未识别到条款号标题（如 3.1 / 4.2.3），无法判断三段式结构是否完整",
            advice="建议材料按条款号分节、用标题样式排版；若正文为纯图片，需保证每页顶部有条款号。"))
    return out


# ---------------------------------------------------------------- C 截图合规
def shot_images(p, min_area: float = 0.06,
                min_w: float = 0.15, min_h: float = 0.05) -> list:
    """页面上的「截图级」图块：排除页眉横幅、logo、图标、花边。

    面积、宽、高三个条件都要满足——封面上的 980×200 横条只有 4% 面积，
    是版式装饰，不该参与「截图是否完整」的判定。
    """
    if not p.images:
        return []
    out = []
    for b in p.images:
        if b.width <= 0 or b.height <= 0:
            continue
        if b.width / max(p.width, 1) < min_w or b.height / max(p.height, 1) < min_h:
            continue
        if (b.width * b.height) / max(p.width * p.height, 1) < min_area:
            continue
        out.append(b)
    return out


def rule_c_fullscreen(ctx) -> list[Finding]:
    """判定「截图是否被裁剪」——只看图**自身**，不看它在页面上占多宽。

    旧判据有两个系统性误报（实测某院基础项 250 页命中 77 页，其中 66 页是误报）：
    · 手机竖屏截图 486×1080，宽高比 0.45 < min_aspect(0.5) → 被判成"条带裁剪"，
      而 9:19.5 正是手机屏幕的比例，截图本来就这样；
    · 一页拼 3 张竖屏截图时，每张只占页宽 22% < 75% → 被判成"局部裁剪"，
      但那是拼版，每张都可能是完整界面。

    「占宽小」是排版问题（由 C8 负责），与「有没有裁掉内容」是两件事，
    两者混在一条规则里，必然一边误报一边漏报。

    现在的判据只剩两条硬信号：
    1) 宽高比极端：> 4（只截了一条表格行）或 < 0.33（只截了一列/一条竖边）；
    2) 图块超出纸张边界：插入时被页面裁掉。
    """
    cfg = ctx["cfg"]
    min_ar = cfg.get("min_aspect", 0.33)
    max_ar = cfg.get("max_aspect", 4.0)
    bad, total = [], 0
    for d in ctx["docs"]:
        # 跳过封面：封面往往是一条通栏院名横幅（宽高比 5+），那是版式装饰，
        # 不存在"截图是否完整"的语义，报出来只是噪声。
        for p in d.pages[1:]:
            for img in shot_images(p):
                total += 1
                ar = img.width / max(img.height, 1.0)
                clipped = (img.bbox[0] < -1.0 or img.bbox[1] < -1.0
                           or img.bbox[2] > p.width + 1.0 or img.bbox[3] > p.height + 1.0)
                if ar > max_ar or ar < min_ar:
                    bad.append((d, p, img, ar, "条带"))
                elif clipped:
                    bad.append((d, p, img, ar, "越界"))
    out: list[Finding] = []
    if bad:
        evs = [_ev(d, p, bbox=img.bbox,
                   note=(f"宽高比 {ar:.2f}（{img.width:.0f}×{img.height:.0f}pt），"
                         + ("疑似只截了局部条带" if kind == "条带" else "图块超出纸张边界，已被裁掉")))
               for d, p, img, ar, kind in bad[:cfg["max_evidence"]]]
        out.append(Finding(
            code="C1", title="截图是否完整（非局部裁剪）", severity=WARN,
            message=f"{len(bad)}/{total} 张截图疑似被裁剪（条带截图或超出纸张边界），"
                    "专家会质疑是否为完整系统界面",
            advice="截图应取自完整窗口（含菜单栏、功能按钮、状态栏），避免只截表格局部；"
                   "确需放大细节时，应同时保留完整界面图。手机竖屏截图本身细长是正常的，不算裁剪。",
            evidence=evs, count=len(bad)))
    return out


def rule_c_hospital(ctx) -> list[Finding]:
    """只检查含截图的页——纯文字说明页本来就不会有院名水印。"""
    cfg, out = ctx["cfg"], []
    for d in ctx["docs"]:
        miss = []
        for p in d.pages:
            if not p.images and p.source != "ocr":
                continue
            flat = p.flat
            if d.hospital_hint and d.hospital_hint in flat:
                continue
            if any(k in flat for k in cfg["hospital_keywords"]):
                continue
            miss.append(p)
        shot_pages = [p for p in d.pages if p.images or p.source == "ocr"]
        if miss and len(miss) >= max(1, len(shot_pages) * 0.5):
            out.append(Finding(
                code="C2", title="截图是否含医院标识", severity=WARN,
                message=f"{d.name}：{len(miss)}/{len(shot_pages)} 张截图的页面未见医院名称/科室标识，"
                        "专家无法确认是本院生产环境",
                advice="截图需露出系统登录后右上角或页头的医院名称、科室、当前用户，证明是本院真实账号。",
                evidence=[_ev(d, p, note="未见院名标识") for p in miss[:cfg["max_evidence"]]],
                count=len(miss)))
    return out


def rule_c_timestamp(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    for d in ctx["docs"]:
        shot_pages = [p for p in d.pages if p.images or p.source == "ocr"]
        if not shot_pages:
            continue
        miss = [p for p in shot_pages
                if not DATE_RE.search(p.mflat) and not TIME_RE.search(p.mflat)]
        if len(miss) >= max(1, len(shot_pages) * 0.5):
            out.append(Finding(
                code="C3", title="截图是否含时间信息", severity=WARN,
                message=f"{d.name}：{len(miss)}/{len(shot_pages)} 张截图的页面未见日期/时间，无法体现材料时效性",
                advice="保留系统状态栏或业务时间列（如医嘱时间、报告时间），并确保任务栏系统时间可见。",
                evidence=[_ev(d, p, note="未见时间") for p in miss[:cfg["max_evidence"]]],
                count=len(miss)))
    return out


_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK = "10X98765432"
_ID_PROV = {"11", "12", "13", "14", "15", "21", "22", "23", "31", "32", "33", "34",
            "35", "36", "37", "41", "42", "43", "44", "45", "46", "50", "51", "52",
            "53", "54", "61", "62", "63", "64", "65", "71", "81", "82", "91"}
_URLISH_RE = re.compile(r"[A-Za-z]+://|/#/|[?&][A-Za-z_]+=")
_ACCOUNT_CTX = ("账号", "用户名", "操作员", "登录", "登录名", "姓名", "患者", "科室",
                "医生", "护士", "病区", "权限", "角色")


def _valid_idcard(s: str) -> bool:
    """18 位身份证校验：省份码 + 出生日期 + 校验位。

    OCR 会把 16—18 位的单据流水号读成"身份证"（实测 202004161433357544），
    不校验就直接判"隐私未脱敏"是硬伤级误报，必须按国标校验位过滤。
    """
    if len(s) != 18 or s[:2] not in _ID_PROV:
        return False
    try:
        y, mo, da = int(s[6:10]), int(s[10:12]), int(s[12:14])
    except ValueError:
        return False
    if not (1900 <= y <= 2026 and 1 <= mo <= 12 and 1 <= da <= 31):
        return False
    total = sum(int(c) * w for c, w in zip(s[:17], _ID_WEIGHTS))
    return _ID_CHECK[total % 11].upper() == s[17].upper()


# 「测试」在医疗信息化材料里大量出现在**专业表述**中：渗透测试、压力测试、性能测试、
# 并发测试、等保测评、测试环境/测试用例。这些不是测试账号，判成痕迹是纯误报
# （实测①：一份材料第 20 页「每季度组织漏洞扫描与渗透测试」被判 C4 必改；
#  实测②：4S 材料第 174 页嵌的**等保测评报告截图**里「本次安全等测评采用访谈、核查和
#         测试等测评方法」，同样被判必改 —— 两处误报各把整份材料压成"不合格"。
#         ②还带 OCR 误差：「等保测评」被读成「等测评」，「核查」读成「核」。）
#
# 结论：不能靠「出现测试二字」判定，只能靠**有没有账号/数据这个宾语**；
# 另外整句在讲测评方法/过程的，即使提到"测试账号"也是测评机构的工作方式，不是材料缺陷。
_METHOD_SENT = re.compile(
    r"(测评|评估|访谈|核查|核验|抽查|检查)\s*(方法|方式|手段|过程|流程|方案|报告|结论)"
    r"|(采用|通过|运用).{0,30}(测评|访谈|核查|核验)"
    r"|(渗透|压力|性能|安全|接口|兼容|并发|负载|攻防|应急|灾备|回归|单元|集成|验收|联调)\s*测试"
    r"|测试\s*(环境|用例|方案|报告|计划|工具|流程|方法|标准|步骤|内容|过程|阶段|范围|人员)"
    r"|等.{0,3}测评|等级.{0,2}保护|漏洞扫描|演练|复测")
# 属于「测试」词族的词（泛词/复合词），整句在讲测评方法时一律不判痕迹
_TEST_FAMILY = ("测试", "测试账号", "测试患者", "测试科室", "测试医生", "试用")
# 「测试」必须挂在账号/数据类名词上才算痕迹（对应标准里的"测试账号/测试数据"）
_TRACE_NOUN = re.compile(
    r"(测试|试用|演示|样例|demo|Demo)\s*"
    r"(账号|帐号|账户|用户名|用户|工号|人员|医生|护士|科室|病区|患者|病人|病历|病案"
    r"|数据|记录|单据|订单|条目|样例|图片|影像)")
# 账号字段的值直接写成「测试」的情形（用户名：测试）
_TRACE_FIELD = re.compile(
    r"(账号|帐号|用户名|用户|操作员|登录名|姓名|角色|科室|医生|护士|患者|病人)"
    r"\s*[:：=]\s*(测试|TEST|Test|test|demo|Demo|演示|样例)\b"
    r"|^\s*(测试|test|demo)\s*[:：]")
# 材料自述"测试数据已清理/不涉及测试"属合规表述，不能算痕迹
_TRACE_CLEANED = re.compile(
    r"(已清理|已删除|已清除|已销毁|已下线|不再保留|没有测试|无测试|不存在测试|不涉及测试"
    r"|未使用测试|不含测试|不得使用测试|禁止使用测试|严禁使用测试)")


def _test_word_hit(line: str, w: str, cfg, page_text: str = "") -> bool:
    """测试痕迹判定：中文词要排除专业术语；英文词（test/demo/admin）要求中文业务上下文。

    OCR 打开后，`TEST GROUP NO`、`TEST RESULT`、`/360View/test?patientId=`、
    `/manage/admin-all/` 这类系统英文标签与 URL 会大量误命中——它们是产品界面，
    不是测试账号。英文词必须落在"用户名/账号/操作员/患者…"这类中文标签上下文里。

    中文「测试」是**泛词**（等保测评方法、渗透测试、测试环境、测试报告…），
    单看这一行必然误判，所以要求：整页里存在「测试 + 账号/数据」这类宾语才成立，
    且该句不是在讲"测试数据已清理"。page_text 传入整页文字，抗 OCR 断行。
    """
    if _URLISH_RE.search(line):
        return False
    if not w.isascii():
        if w not in line:
            return False
        ctx_text = (page_text or "") + "\n" + line
        # 材料自己声明"已清理/不涉及/禁止使用测试"——这是合规表述，不是痕迹
        if _TRACE_CLEANED.search(ctx_text):
            return False
        # 整句在讲测评方法/测试环境/渗透测试——专业表述，不是痕迹
        if w in _TEST_FAMILY and _METHOD_SENT.search(line):
            return False
        if w == "测试":
            # 泛词：必须有账号/数据宾语，或作为账号字段的值出现
            return bool(_TRACE_NOUN.search(ctx_text) or _TRACE_FIELD.search(line))
        return True
    if not re.search(r"[\u4e00-\u9fa5]", line):
        return False
    if not any(c in line for c in _ACCOUNT_CTX):
        return False
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(w)}(?![A-Za-z0-9])", line, re.I) is not None


def rule_c_test_account(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    hits, seen = [], set()
    for d in ctx["docs"]:
        for p in d.pages:
            ptext = "\n".join(ln.text for ln in p.lines)
            for ln in p.lines:
                for w in cfg["test_account_words"]:
                    key = (d.name, p.index, w)
                    if key in seen:
                        break
                    if _test_word_hit(ln.text, w, cfg, ptext):
                        hits.append((d, p, ln, w))
                        seen.add(key)
                        break
    if hits:
        out.append(Finding(
            code="C4", title="测试账号/测试数据痕迹", severity=BLOCKER,
            message=f"检测到 {len(hits)} 处疑似测试账号或测试数据痕迹——这是评级材料最致命的硬伤",
            advice="全部改用生产环境真实账号重新截图；不得出现 test/测试/演示/张三李四/系统管理员默认账号。",
            evidence=[_ev(d, p, bbox=ln.bbox, snippet=ln.text, note=f"命中「{w}」")
                      for d, p, ln, w in hits[:cfg["max_evidence"]]],
            count=len(hits)))
    return out


def rule_c_privacy(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    idc, phones, names = [], [], []
    seen_phone, seen_name, name_pages = set(), set(), set()
    for d in ctx["docs"]:
        for p in d.pages:
            for ln in p.lines:
                for m in IDCARD_RE.finditer(ln.text):
                    if any(k in ln.text for k in ("单号", "病案号", "住院号", "编号", "条码")):
                        continue
                    if not _valid_idcard(m.group()):
                        continue      # 校验位不符：单据流水号/OCR 误读，不算身份证
                    idc.append((d, p, ln, m.group()))
                for m in PHONE_RE.finditer(ln.text):
                    v = m.group()
                    if v in seen_phone:      # 同一患者多个页面重复出现只算一处
                        continue
                    seen_phone.add(v)
                    phones.append((d, p, ln, v))
                for nm in patient_names_in(ln.text, ln):
                    name_pages.add((d.name, p.index))
                    if nm in seen_name:      # 同名多页只报一次，页数另外统计
                        continue
                    seen_name.add(nm)
                    names.append((d, p, ln, nm))
    if idc:
        out.append(Finding(
            code="C5", title="患者身份信息未脱敏", severity=BLOCKER,
            message=f"发现 {len(idc)} 处校验通过的 18 位身份证号，隐私未脱敏",
            advice="对姓名、身份证号做遮蔽处理后重新截图；注意病案号、申请单号等关联标识需保留。",
            evidence=[_ev(d, p, bbox=ln.bbox, snippet=ln.text) for d, p, ln, _ in idc[:cfg["max_evidence"]]],
            count=len(idc)))
    if phones:
        out.append(Finding(
            code="C5b", title="手机号未脱敏", severity=WARN,
            message=f"发现 {len(phones)} 个不同的 11 位手机号（已按号码去重）",
            advice="患者手机号应部分遮蔽（如 138****1234）。",
            evidence=[_ev(d, p, bbox=ln.bbox, snippet=ln.text) for d, p, ln, _ in phones[:cfg["max_evidence"]]],
            count=len(phones)))
    if names:
        sample = "、".join(nm for _, _, _, nm in names[:3])
        out.append(Finding(
            code="C5c", title="患者姓名未脱敏", severity=WARN,
            message=(f"发现 {len(names)} 个未遮蔽的患者姓名（如 {sample}），"
                     f"分布在 {len(name_pages)} 页；同一份材料里的姓名应统一遮蔽"),
            advice=("患者姓名统一改为「张*」或「张**」（或「某某」），与本册其他截图保持一致；"
                    "病案号、申请单号、报告单号等关联标识必须保留，否则流程无法串联。"),
            evidence=[_ev(d, p, bbox=ln.bbox, snippet=ln.text, note=f"姓名「{nm}」")
                      for d, p, ln, nm in names[:cfg["max_evidence"]]],
            count=len(names)))
    return out


def rule_c_link_id(ctx) -> list[Finding]:
    """数据质量分册是统计结果，本身不含患者关联标识，不做此判定。"""
    out = []
    all_labels = APPLY_LABELS + REPORT_LABELS + MRN_LABELS
    for d in ctx["docs"]:
        if d.kind == KIND_QUALITY:
            continue
        found = set()
        for p in d.pages:
            flat = p.flat
            exact = [lab for lab in all_labels if lab in flat]
            if exact:
                found.update(exact)
            else:
                fz = _label_hit(flat, all_labels)
                if fz:
                    found.add(fz)
        if not found:
            out.append(Finding(
                code="C6", title="关联标识是否保留", severity=BLOCKER,
                message=f"{d.name}：全册未见病案号/申请单号等关联标识，脱敏过度导致流程无法串联",
                advice="脱敏只针对姓名、身份证、电话等身份信息；病案号、申请单号、报告单号必须保留且各环节一致。",
                evidence=[_ev(d, d.pages[0])] if d.pages else []))
    return out


def rule_c_env(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    hits = []
    for d in ctx["docs"]:
        for p in d.pages:
            for ln in p.lines:
                for w in cfg["env_words"]:
                    if w.lower() in ln.text.lower():
                        hits.append((d, p, ln, w))
                        break
    if hits:
        out.append(Finding(
            code="C7", title="截图环境残留（浏览器/任务栏/开发工具）", severity=WARN,
            message=f"检测到 {len(hits)} 处环境残留痕迹（地址栏、本机路径、桌面、控制台等）",
            advice="用专用电脑截图，关闭无关程序与浏览器其他标签，避免暴露 localhost、本机路径、调试窗口。",
            evidence=[_ev(d, p, bbox=ln.bbox, snippet=ln.text, note=f"命中「{w}」")
                      for d, p, ln, w in hits[:cfg["max_evidence"]]],
            count=len(hits)))
    return out


def _main_image(p):
    """一页只取最大的那张图当主截图（其余是图标、页眉小图）。"""
    if not p.images:
        return None
    return max(p.images, key=lambda b: b.width * b.height)


def rule_c_resolution(ctx) -> list[Finding]:
    """截图清晰度分两种**互不相同**的毛病，修法也不同。

    · 显示占比小：图在版面上只占半栏。字小是"排版"问题，源图够清晰时
      把图拉宽即可（Word 里插的是同一张图，拉宽不损失信息）。
    · 源分辨率不足：图铺满正文宽度，但**原始像素**就那么点，折算出的
      有效 DPI 低于打印线（150dpi）——这种放大只会更糊，必须重新截图。

    早先只看「显示宽度折算 96dpi 像素」，等于把第一种当第二种报，
    于是「明明很清的截图被说分辨率低」；反过来铺满宽度的低像素图又漏报。
    """
    cfg = ctx["cfg"]
    min_w = cfg.get("min_image_width_px", 700)
    min_dpi = cfg.get("min_image_dpi", 150)
    narrow: list[tuple] = []
    lowdpi: list[tuple] = []
    for d in ctx["docs"]:
        for p in d.pages:
            i = _main_image(p)
            if i is None or i.width <= 0:
                continue
            disp = i.width / 72.0 * 96          # 折算成 96dpi 下的显示像素宽
            dpi = (i.px_w / (i.width / 72.0)) if i.px_w else 0.0
            if disp < min_w:
                narrow.append((d, p, disp, dpi))
            if dpi and dpi < min_dpi:
                lowdpi.append((d, p, dpi, i.px_w))

    out: list[Finding] = []
    if narrow:
        out.append(Finding(
            code="C8", title="截图在页面上占比偏小", severity=INFO,
            message=(f"{len(narrow)} 页截图显示宽度偏窄（折算 <{min_w}px@96dpi，约占正文宽度一半），"
                     f"打印后界面上的字偏小"),
            advice=("这类是排版问题，把图在 Word 里拉宽到正文宽度就行，不必重新截图；"
                    "下方逐页标了有效 DPI——≥150dpi 的放大不会糊，低于 150dpi 的才会，需重新截。"),
            evidence=[_ev(d, p, note=(
                f"显示约 {disp:.0f}px@96dpi"
                + (f"，有效 {dpi:.0f}dpi（可放大）" if dpi >= min_dpi
                   else (f"，有效 {dpi:.0f}dpi（放大后发虚，宜重截）" if dpi else ""))))
                for d, p, disp, dpi in narrow[:cfg["max_evidence"]]],
            count=len(narrow)))
    if lowdpi:
        px_min = min(x[3] for x in lowdpi)
        px_max = max(x[3] for x in lowdpi)
        span = f"{px_min}px" if px_min == px_max else f"{px_min}—{px_max}px"
        out.append(Finding(
            code="C8b", title="截图源分辨率不足", severity=INFO,
            message=(f"{len(lowdpi)} 页截图铺满版心，但源图只有 {span} 宽，"
                     f"有效分辨率低于 {min_dpi}dpi，打印后线条与字会发虚"),
            advice=("这类放大无效——必须重新获取：浏览器/客户端 100% 缩放后截原尺寸，"
                    "别用截图工具的缩放、别用微信/QQ 转图（会二次压缩），"
                    "能用系统导出 PDF 的优先导出而不截图。"),
            evidence=[_ev(d, p, note=f"源图宽 {px}px，铺到 {p.width:.0f}pt 页宽上"
                                     f"→ 有效 {dpi:.0f}dpi")
                      for d, p, dpi, px in lowdpi[:cfg["max_evidence"]]],
            count=len(lowdpi)))
    return out


# ---------------------------------------------------------------- D 数据一致性
APPLY_LABELS = ("申请单号", "申请号", "申请编号", "申请ID", "申请流水号")
REPORT_LABELS = ("报告单号", "报告号", "报告编号", "报告ID", "条码号")
MRN_LABELS = ("病案号", "住院号", "门诊号", "患者ID", "病人ID", "就诊号")
CODE_TOKEN = re.compile(r"[A-Za-z]{0,4}\d{5,}[A-Za-z0-9]*")


def _hamming_le1(a: str, b: str) -> bool:
    """仅允许「一个视觉相似字」的差异。

    不能放宽成任意一字之差：中文里「住院医嘱管理」与「住院号」只差一个字，
    放开了会把表格标题整行误判成住院号标签，进而把申请单号当成住院号取值。
    """
    if len(a) != len(b):
        return False
    diff = None
    for x, y in zip(a, b):
        if x != y:
            if diff is not None:
                return False
            diff = (x, y)
    if diff is None:
        return True
    return diff in CONFUSE_PAIRS


CONFUSE_PAIRS = {
    ("案", "幸"), ("幸", "案"), ("案", "棠"), ("棠", "案"), ("案", "菜"), ("菜", "案"),
    ("号", "弓"), ("弓", "号"), ("号", "亏"), ("亏", "号"),
    ("单", "単"), ("単", "单"), ("单", "亶"), ("亶", "单"),
    ("请", "清"), ("清", "请"), ("请", "青"), ("青", "请"), ("请", "诸"), ("诸", "请"),
    ("嘱", "瞩"), ("瞩", "嘱"), ("嘱", "屬"), ("屬", "嘱"),
    ("值", "値"), ("値", "值"), ("值", "直"), ("直", "值"),
    ("码", "马"), ("马", "码"), ("码", "玛"), ("玛", "码"),
    ("医", "医"), ("嘱", "属"), ("属", "嘱"),
    ("院", "阮"), ("阮", "院"), ("诊", "疹"), ("疹", "诊"),
}


def _label_span(text: str, labels) -> Optional[tuple[str, int]]:
    """返回 (命中标签, 起始偏移)。先精确匹配，再视觉相似字容错。"""
    if not text:
        return None
    for lab in labels:
        i = text.find(lab)
        if i >= 0:
            return lab, i
    for lab in labels:
        if len(lab) < 3:
            continue
        n = len(lab)
        for i in range(len(text) - n + 1):
            if _hamming_le1(text[i:i + n], lab):
                return lab, i
    return None


def _label_hit(text: str, labels) -> Optional[str]:
    hit = _label_span(text, labels)
    return hit[0] if hit else None


def _codes(ctx, labels) -> list[tuple]:
    """抽取“标签 + 编号”。

    两条路子并用：
    1) 行内式：`申请单号 SQ20261129001`（页脚/正文常见）；
    2) 表头列对齐：标签在表头单元格，编号出现在下方同一 x 区间
       —— HIS 截图绝大多数是这种表格形态，仅靠行内正则抓不到。
    标签匹配容错一个字符，避免 OCR 把「病案号」识成「病幸号」后整条规则失效。
    """
    found, seen = [], set()

    def add(d, p, bbox, lab, val):
        key = (d.name, p.index, val)
        if key in seen:
            return
        seen.add(key)
        found.append((d, p, bbox, lab, val))

    for d in ctx["docs"]:
        for p in d.pages:
            for ln in p.lines:
                span = _label_span(ln.text, labels)
                if not span:
                    continue
                lab, idx = span
                tail = ln.text[idx + len(lab):]
                t = CODE_TOKEN.search(tail)
                if t:
                    add(d, p, ln.bbox, lab, t.group())
                    continue
                lab_words = [w for w in ln.words if _label_hit(w.text, labels)]
                if lab_words:
                    lx0 = min(w.x0 for w in lab_words)
                    lx1 = max(w.x1 for w in lab_words)
                else:
                    # OCR 常把「申请单号」拆成「申 请 单 号」四个单字词，
                    # 此时整行就是表头单元格，直接用行 bbox 当列区间。
                    lx0, lx1 = ln.x0, ln.x1
                for ln2 in p.lines:
                    if ln2 is ln or ln2.y0 <= ln.y1:
                        continue
                    for w in ln2.words:
                        val = w.text.strip()
                        if not CODE_TOKEN.fullmatch(val):
                            continue
                        if w.x0 >= lx0 - 24 and w.x1 <= lx1 + 48:
                            add(d, p, w.bbox, lab, val)
    return found


def rule_d_apply_no(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    applies = _codes(ctx, APPLY_LABELS)
    reports = _codes(ctx, REPORT_LABELS)
    if not reports:
        return []
    apply_vals = {a[4] for a in applies}
    coupled = [r for r in reports if r[4] in apply_vals]
    orphan = [r for r in reports if r[4] not in apply_vals]
    if orphan and not coupled and apply_vals:
        out.append(Finding(
            code="D1", title="申请单号与报告单号无法配对", severity=WARN,
            message=f"抽取到 {len(reports)} 个报告/条码编号，但没有一个能与申请单号对应，流程不闭环",
            advice="同一患者同一检查，申请单→执行→报告→临床查阅应共用同一申请单号；"
                   "建议以唯一申请单号作跨系统关联主键，同一患者的单号在前后环节保持完全一致。",
            evidence=[_ev(d, p, bbox=bb, snippet=f"{lb} {v}")
                      for d, p, bb, lb, v in orphan[:cfg["max_evidence"]]],
            count=len(orphan)))
    elif orphan and not apply_vals:
        # 一个申请单号都没抽到：这是抽取能力问题（截图没截到申请环节/OCR 读错），
        # 不能据此断言"流程不闭环"。
        out.append(Finding(
            code="D1", title="未能核验编号串联", severity=INFO,
            message=f"抽到 {len(reports)} 个报告/条码编号，但全册未抽到申请单号，"
                    f"无法核对申请→报告是否同一单号",
            advice="补一张带“申请单号”字段的申请/开单界面截图（单号需与报告页一致），"
                   "或确认截图里该字段未被裁掉。",
            evidence=[_ev(d, p, bbox=bb, snippet=f"{lb} {v}")
                      for d, p, bb, lb, v in orphan[:cfg["max_evidence"]]],
            count=len(orphan)))
    elif orphan:
        out.append(Finding(
            code="D1b", title="部分编号无对应申请单", severity=INFO,
            message=f"{len(orphan)} 个报告/条码编号在材料中找不到对应申请单号，可能存在未串联的截图",
            advice="补齐这些编号对应的申请环节截图，或在截图说明中标注来源单据。",
            evidence=[_ev(d, p, bbox=bb, snippet=f"{lb} {v}")
                      for d, p, bb, lb, v in orphan[:cfg["max_evidence"]]],
            count=len(orphan)))
    ctx["stats"]["apply_no"] = sorted(apply_vals)[:50]
    ctx["stats"]["report_no"] = sorted({r[4] for r in reports})[:50]
    ctx["stats"]["paired_no"] = len(coupled)
    return out


def _mrn_canon(v: str) -> str:
    """病案号归一：只留数字，过滤明显的 OCR 残渣与流水号。"""
    d = re.sub(r"\D", "", v or "")
    if len(d) < 5 or len(d) > 12:
        return ""
    if len(set(d)) == 1:          # 00000 / 111111
        return ""
    return d


def _lev1(a: str, b: str) -> bool:
    """编辑距离 ≤1（OCR 少认/多认一位数字）。"""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(1 for x, y in zip(a, b) if x != y) <= 1
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = j = 0
    diff = 0
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
            continue
        diff += 1
        if diff > 1:
            return False
        j += 1
    return True


def _cluster(vals: list[str]) -> dict[str, int]:
    """把 OCR 一字之差的号码归到同一代表值。"""
    reps: dict[str, int] = {}
    for v in vals:
        for rep in reps:
            if _lev1(v, rep):
                reps[rep] += 1
                break
        else:
            reps[v] = 1
    return reps


def rule_d_mrn(ctx) -> list[Finding]:
    """病案号一致性。

    两条判据分开看，避免把"材料里本来就有很多患者"当成问题：
      · D2 同一条款块内出现多个病案号 —— 一条功能截图取自不同患者，专家无法串联流程（真问题）
      · D2b 全册号码种类过多 —— 只作提示（大册材料本身覆盖多患者，且 OCR 会放大差异）
    """
    cfg = ctx["cfg"]
    out = []
    mrn = _codes(ctx, MRN_LABELS)
    if not mrn:
        return out

    per_label: dict[str, list[str]] = defaultdict(list)
    for _d, _p, _bb, lb, v in mrn:
        c = _mrn_canon(v)
        if c:
            per_label[lb].append(c)

    # —— 按条款块核对 ——
    bad_blocks = []
    for d in ctx["docs"]:
        blocks = build_blocks(d)
        for b in blocks:
            lo, hi = b["start_page"], b["end_page"]
            vals = [c for (_dd, p, _bb, _lb, v) in mrn
                    if p.index is not None and lo <= p.index <= hi
                    for c in [_mrn_canon(v)] if c]
            if not vals:
                continue
            reps = _cluster(vals)
            if len(reps) > 1:
                bad_blocks.append((d, b, sorted(reps)[:4]))
    if bad_blocks:
        d0, b0, s0 = bad_blocks[0]
        out.append(Finding(
            code="D2", title="同一条款内病案号不一致", severity=WARN,
            message=f"{len(bad_blocks)} 个条款块内出现多个不同病案号"
                    f"（如「{b0['code']} {b0['title']}」：{'、'.join(s0)}），"
                    f"同一功能的链路截图应取自同一患者",
            advice="同一条款的申请→执行→报告→查阅截图用同一患者同一就诊记录，"
                   "专家才能顺着病案号/申请单号串起闭环。",
            evidence=[_ev(d, d.page(b["start_page"]), bbox=b.get("bbox"),
                          snippet=f"{b['code']} {b['title']}",
                          note=f"P{b['start_page']}-P{b['end_page']}，{'/'.join(s)}")
                      for d, b, s in bad_blocks[:cfg["max_evidence"]]],
            count=len(bad_blocks)))

    for lb, vals in per_label.items():
        reps = _cluster(vals)
        if len(reps) > 8:
            out.append(Finding(
                code="D2b", title=f"{lb}种类偏多", severity=INFO,
                message=f"全册识别到 {len(reps)} 个不同{lb}（已归并 OCR 一字之差），"
                        f"如属多患者取材属正常，请抽查同一流程是否同一患者",
                advice="若同一功能的多张截图分属不同患者，建议统一为同一就诊记录再截图。",
                count=len(reps)))
    ctx["stats"]["mrn_count"] = {k: len(_cluster(v)) for k, v in per_label.items()}
    return out


def rule_d_price(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    price_map = defaultdict(list)
    for d in ctx["docs"]:
        for p in d.pages:
            for ln in p.lines:
                m = PRICE_RE.match(ln.text.strip())
                if not m:
                    continue
                name, price = m.group(1), m.group(2)
                if len(name) < 2:
                    continue
                price_map[name].append((d, p, ln, price))
    conflicts = {k: v for k, v in price_map.items() if len({x[3] for x in v}) > 1}
    if conflicts:
        evs, total = [], 0
        for name, items in list(conflicts.items())[:cfg["max_evidence"]]:
            total += 1
            for d, p, ln, price in items[:3]:
                evs.append(_ev(d, p, bbox=ln.bbox, snippet=ln.text, note=f"{name} = {price}"))
        out.append(Finding(
            code="D3", title="同名药品/项目单价不一致", severity=WARN,
            message=f"{len(conflicts)} 个名称在不同页面出现不同单价，门诊与住院口径可能不一致",
            advice="全院统一药品字典并统一价格口径；若确为不同规格/不同医保类型，需在截图说明中注明。",
            evidence=evs, count=len(conflicts)))
    return out


_RANGE_BAD_NAME = ("日期", "时间", "年", "月", "日", "岁", "次", "天", "页", "号", "码",
                   "床", "点", "分", "度", "元", "％", "%")


def rule_d_reference_range(ctx) -> list[Finding]:
    """检验参考范围一致性。

    OCR 会把日期区间「2022-6-23」「2-08-0」读成"项目 下限-上限"，
    这类命中全部是误报，必须按"名称像检验项目 + 数值不在年份区间"过滤。
    """
    cfg, out = ctx["cfg"], []
    rng = defaultdict(list)
    for d in ctx["docs"]:
        for p in d.pages:
            for ln in p.lines:
                for m in RANGE_RE.finditer(ln.text):
                    name = m.group(1).strip()
                    if len(name) < 3:
                        continue
                    if any(k in name for k in _RANGE_BAD_NAME):
                        continue
                    if not re.search(r"[\u4e00-\u9fa5]", name):
                        continue
                    try:
                        lo, hi = float(m.group(2)), float(m.group(3))
                    except ValueError:
                        continue
                    if lo == hi or lo > hi:
                        continue
                    if (1900 <= lo <= 2100) or (1900 <= hi <= 2100) or hi > 20000:
                        continue      # 年份区间，不是参考值
                    rng[name].append((d, p, ln, f"{m.group(2)}-{m.group(3)}"))
    conflicts = {k: v for k, v in rng.items() if len({x[3] for x in v}) > 1}
    if not conflicts:
        return []
    evs = []
    for name, items in list(conflicts.items())[:cfg["max_evidence"]]:
        for d, p, ln, r in items[:3]:
            evs.append(_ev(d, p, bbox=ln.bbox, snippet=ln.text, note=f"{name} = {r}"))
    return [Finding(
        code="D4", title="检验参考范围两端不一致", severity=WARN,
        message=f"{len(conflicts)} 个检验项目的参考范围在材料中出现不同取值（检验端与临床端口径不一致）",
        advice="参考范围应统一取自检验科字典并由临床端直接调用同一份数据，不能各自维护。",
        evidence=evs, count=len(conflicts))]


def rule_d_stat_period(ctx) -> list[Finding]:
    cfg = ctx["cfg"]
    dates = []
    for d in ctx["docs"]:
        for p in d.pages:
            for m in DATE_RE.finditer(p.mflat):
                y, mo, da = int(m.group(1)), int(m.group(2)), int(m.group(3))
                if 1 <= mo <= 12 and 1 <= da <= 31:
                    dates.append((y, mo, da, d, p))
    if len(dates) < 2:
        return []
    dmin = min(dates, key=lambda x: (x[0], x[1], x[2]))
    dmax = max(dates, key=lambda x: (x[0], x[1], x[2]))
    try:
        from datetime import date
        span = (date(dmax[0], dmax[1], dmax[2]) - date(dmin[0], dmin[1], dmin[2])).days
    except ValueError:
        return []
    if span < cfg["min_stat_days"]:
        return [Finding(
            code="D5", title="统计类数据时间跨度不足", severity=WARN,
            message=f"材料中日期跨度为 {span} 天（{dmin[0]}-{dmin[1]:02d}-{dmin[2]:02d} ~ "
                    f"{dmax[0]}-{dmax[1]:02d}-{dmax[2]:02d}），低于统计类截图要求的 {cfg['min_stat_days']} 天",
            advice="统计类截图应覆盖不少于一个月的数据范围，建议取自然月区间并保留查询条件区域。",
            evidence=[_ev(dmin[3], dmin[4], note="最早日期"), _ev(dmax[3], dmax[4], note="最晚日期")],
            count=cfg["min_stat_days"] - span)]
    ctx["stats"]["date_span_days"] = span
    return []


# ---------------------------------------------------------------- E 覆盖与闭环
def rule_e_clause_lib(ctx) -> list[Finding]:
    """条款覆盖度：按目标级别核对基本项是否齐全、选择项达标数是否够。

    依据《分级评价标准》整体应用水平评价方法：
      基本项 —— 目标级别下必须全部实现，且有效应用≥80%
      选择项 —— 基本项+选择项达标数不得低于该级别要求（如 4 级：16+10）
    """
    cov = ctx.get("coverage") or {}
    if not cov:
        return []
    if cov.get("mode") in ("gate", "4s"):
        # 2025 版：赋分制、无基本项/选择项之分，覆盖度交给 S 系列门槛核验
        # 智慧服务（4S）：有基本项/选择项，但达标要按「项目功能是否实现 + 应用比例」判，
        #   这里给不出（也不该猜），改由 rule_s_std4s 出清单与材料缺项，本规则让行。
        ctx["stats"]["coverage"] = {k: cov.get(k) for k in
                                    ("level", "version", "doc_no", "scope", "mode",
                                     "gates_total", "gates_missing",
                                     "projects_total", "projects_found")}
        return []
    cfg = ctx["cfg"]
    lv = cov.get("level") or 0
    roles = cov.get("roles") or {}
    scope = cov.get("scope") or "both"
    out = []

    missing = cov.get("missing_basic") or []
    if missing and scope == "option":
        # 只交了选择项分册时，基本项没材料是"未提供"，不能判成缺件（否则必改项直接压死评分）
        out.append(Finding(
            code="E1a", title=f"仅选择项口径（基本项不评价）",
            severity=INFO,
            message=f"本次按选择项标准评价：未提交基本项分册，"
                    f"{lv} 级 {cov['basic_total']} 个基本项不参与缺件判定"
                    f"（材料中顺带识别到 {cov['basic_covered']} 个，仅供参考）",
            advice="正式申报时基本项必须全部齐备（每项有效应用≥80%、数据质量≥0.5）；"
                   "补齐后可切到“全量口径”复核。"))
    elif missing:
        evs = [Evidence(doc="条款库", page=0,
                        snippet=f"{no:02d} {name}" if isinstance(no, int) else f"{no} {name}",
                        note=f"{roles.get(no, '')} · {lv}级基本项，材料中未找到任何对应内容")
               for no, name in missing[:cfg["max_evidence"]]]
        out.append(Finding(
            code="E1", title=f"{lv}级基本项缺材料", severity=BLOCKER,
            message=f"目标 {lv} 级共 {cov['basic_total']} 个基本项，"
                    f"材料中只找到 {cov['basic_covered']} 个，缺 {len(missing)} 个："
                    + "、".join(n for _no, n in missing[:6])
                    + ("…" if len(missing) > 6 else ""),
            advice="基本项是整体达标的硬门槛（每项还需有效应用≥80%、数据质量≥0.5）。"
                   "确实不涉及的项目，须在对应位置写明“本院不涉及”及理由，不能整条缺失。",
            evidence=evs, count=len(missing)))

    need = cov.get("need_option") or 0
    if need:
        got = cov.get("option_covered") or 0
        if got < need:
            out.append(Finding(
                code="E1b", title=f"{lv}级选择项达标数不足", severity=WARN,
                message=f"选择项材料覆盖 {got} 个，{lv} 级要求"
                        f"（基本项+选择项）中至少 {need} 个选择项达标"
                        f"（可选范围 {cov['option_total']} 个）",
                advice=f"补充 {need - got} 个以上选择项的实证材料；优先选本院实际在用、"
                       "截图容易取全的项目。",
                count=need - got))
        else:
            out.append(Finding(
                code="E1c", title=f"{lv}级条款覆盖度", severity=INFO,
                message=(f"仅选择项口径：选择项覆盖 {got} 个（要求≥{need}），达标" if scope == "option"
                         else f"基本项 {cov['basic_covered']}/{cov['basic_total']} 已覆盖，"
                              f"选择项覆盖 {got} 个（要求≥{need}），条款覆盖达标"),
                advice=""))
    elif not missing:
        out.append(Finding(
            code="E1c", title="条款覆盖度", severity=INFO,
            message=f"自定义条款表 {cov['basic_total']} 条，材料中均已找到对应内容",
            advice=""))
    ctx["stats"]["coverage"] = {
        k: cov.get(k) for k in ("level", "version", "scope", "basic_total", "basic_covered",
                                "option_total", "option_covered", "need_option")
    }
    return out


def rule_e_scenes(ctx) -> list[Finding]:
    allflat = "".join(d.flat for d in ctx["docs"])
    if not allflat:
        return []
    has_in = "住院" in allflat
    has_out = "门诊" in allflat
    has_em = "急诊" in allflat
    if has_in and not has_out:
        return [Finding(
            code="E2", title="场景覆盖不全", severity=WARN,
            message="材料中只见住院场景，未见门诊（或急诊）场景，未满足“多种场景”要求",
            advice="同一功能按“门诊 / 住院 / 急诊”分别截取（如适用），并在截图说明中标注场景。")]
    if has_out and not has_in:
        return [Finding(
            code="E2", title="场景覆盖不全", severity=WARN,
            message="材料中未见住院场景，专家会质疑功能覆盖广度",
            advice="补充住院场景截图（住院医嘱、护理记录、住院病历等）。")]
    if not has_em:
        return [Finding(
            code="E2b", title="急诊场景", severity=INFO,
            message="材料中未见急诊场景，如本院设有急诊科建议补充",
            advice="急诊留观、急诊医嘱等场景可作为功能覆盖加分项。")]
    return []


def rule_e_critical_value(ctx) -> list[Finding]:
    """危急值闭环：必须在同一页看到「接收」与「处置」两类动作，才算系统内闭环。
    注意不能拿「处理」当替身——目录标题里就有“病房医嘱处理”，会造成假通过。
    """
    cfg = ctx["cfg"]
    hits = [(d, p) for d in ctx["docs"] for p in d.pages
            if (_label_hit(p.flat, ("危急值",)) or "危急值" in p.flat)
            and "目录" not in p.flat
            and p.flat.count("…") < 3 and p.flat.count("⋯") < 3]
    if not hits:
        return []
    recv_words = ("接收", "签收", "确认", "回读", "已读")
    act_words = ("处置", "处理", "抢救", "随访", "记录")
    closed = []
    for d, p in hits:
        flat = p.flat
        if any(w in flat for w in recv_words) and any(w in flat for w in act_words):
            closed.append((d, p))
    if not closed:
        return [Finding(
            code="E3", title="危急值闭环不完整", severity=WARN,
            message=f"涉及危急值的 {len(hits)} 页中，未见系统内的“接收 + 处置”闭环记录",
            advice="危急值应形成“报告→接收确认→处置→记录”的系统内闭环，登记本仅作辅助；"
                   "截图需覆盖全链路（提示弹窗、接收确认、处置记录、追踪表）。",
            evidence=[_ev(d, p, note="危急值相关页，缺接收/处置环节")
                      for d, p in hits[:cfg["max_evidence"]]],
            count=len(hits))]
    return []


def rule_e_share_dept(ctx) -> list[Finding]:
    cfg = ctx["cfg"]
    allflat = "".join(d.flat for d in ctx["docs"])
    found = [k for k in cfg["share_departments"] if k in allflat]
    if len(found) < 3:
        return [Finding(
            code="E4", title="非数据产生科室共享实证不足", severity=WARN,
            message=f"仅识别到 {len(found)} 个科室（{'、'.join(found) if found else '无'}），"
                    "共享类功能建议用 3 个以上非数据产生科室的账号截图",
            advice="用医务科、护理部、病案室等非数据产生科室账号登录截图，证明数据真正在全院流通，而非仅本科室可见。",
            count=max(0, 3 - len(found)))]
    return []


def rule_e_empty_values(ctx) -> list[Finding]:
    cfg = ctx["cfg"]
    hit_pages = []
    total = 0
    for d in ctx["docs"]:
        for p in d.pages:
            c = p.flat.count("—") + p.flat.count("--")
            if c >= 5:
                hit_pages.append((d, p, c))
                total += c
    if total < 20:
        return []
    return [Finding(
        code="E5", title="界面存在大量空值（未开展项目残留）", severity=INFO,
        message=f"检测到 {total} 处空值占位（—/--），专家会质疑检验/检查项目字典与实际开展项目不匹配",
        advice="按实际开展项目过滤字典后再截图；确需展示全量字典时，应配说明“本院未开展项目默认置灰/隐藏”。",
        evidence=[_ev(d, p, note=f"{c} 处空值") for d, p, c in hit_pages[:cfg["max_evidence"]]],
        count=total)]


# ---------------------------------------------------------------- F 提交前自查
def rule_f_draft(ctx) -> list[Finding]:
    cfg, out = ctx["cfg"], []
    hits = []
    for d in ctx["docs"]:
        for p in d.pages:
            for ln in p.lines:
                for w in cfg["draft_words"]:
                    if w in ln.text:
                        hits.append((d, p, ln, w))
                        break
    if hits:
        out.append(Finding(
            code="F1", title="材料残留“草稿/待补充”等字样", severity=WARN,
            message=f"发现 {len(hits)} 处草稿或待补充标记，直接提交会被判定材料未完成",
            advice="提交前全量替换文档属性、页眉页脚、批注中的草稿标记。",
            evidence=[_ev(d, p, bbox=ln.bbox, snippet=ln.text, note=f"命中「{w}」")
                      for d, p, ln, w in hits[:cfg["max_evidence"]]],
            count=len(hits)))
    return out


def rule_s_std2025(ctx) -> list[Finding]:
    """2025 版《智慧医疗分级评价方法及标准》：出**要求清单**，不下判定。

    ⚠️ 口径纠正（这条改过一次，别再改回去）
        最初用关键词命中直接产出「高风险：X 类门槛证据不全」。实测真实材料
        （台州一院五级分册 334 页）对目标级 38 条指标只有 5 条命中 ≥34%、
        6 条 15~34%、27 条完全没有——不是材料有问题，而是**材料措辞与标准原文
        差异极大**（标准写「下达申请时可获得检验、检查项目信息，包括：标本、
        部位、注意事项」，医院写「开单时自动带出标本类型和注意事项」）。
        关键词永远对不上这种改写，据此扣分等于用尺子量温度。

    现在的分工：
        · 本函数 → 输出**官方指标要求清单**（角色 × 业务项目 × 级别 × 原文），
          告诉医院「这一级到底要交哪几条」，这是确定、可复现的事实；
        · 关键词匹配率 → 只作为「自查提示」，全部 INFO，不计分；
        · 缺失判定 → 交给 AI-2（core/ai_rules.py），它拿着**官方原文**逐条比对，
          结论进「AI 语义提示」区，同样不计分，需人工复核。
    """
    lib = ctx.get("std2025") or {}
    if not lib:
        return []
    level = int(ctx.get("level") or 0) or int((ctx.get("coverage") or {}).get("level") or 4)
    docs = ctx["docs"]
    ev = ctx.get("std2025_eval")
    if ev is None:
        ev = std2025.evaluate(lib, level, docs)
    mat = std2025.load_items()
    items = std2025.target_items(mat, level)
    mx = std2025.evaluate_matrix(mat, level, docs) if items else {}
    # 逐条匹配率要按 code 取回来：target_items() 给的是干净副本，
    # evaluate_matrix() 把 _ratio/_verdict 标在它自己的副本上（曾因此让报告与 Excel 全是空）
    mx_ratio = {it.get("code"): (it.get("_ratio"), it.get("_verdict"))
                for it in (mx.get("items") or [])}
    cfg = ctx["cfg"]
    maxev = int(cfg["max_evidence"])
    scope = (ctx.get("coverage") or {}).get("scope") or "both"
    out: list[Finding] = []

    # ---------- ① 官方指标要求清单：本次评价「要交什么」 ----------
    if items:
        role_set = {it.get("role") for it in items if it.get("role")}
        proj_set = {f"{it.get('role_no')}|{it.get('project')}" for it in items}
        ratio = (mx.get("covered", 0) or 0) / max(1, mx.get("items_total", 1))
        out.append(Finding(
            code="S0",
            title=f"[2025版] {level} 级官方指标要求 {len(items)} 条",
            severity=INFO,
            message=(f"按官方附表还原，{level} 级共 {len(items)} 条指标，覆盖 "
                     f"{len(role_set)} 个角色、{len(proj_set)} 个业务项目；"
                     f"其中材料能对上关键词表述的约 {round(ratio * 100)}%（仅作定位参考）"),
            advice=("逐条对照报告「2025 版指标要求对照」准备界面截图与实现方式说明。"
                    "赋分制：关键功能 5 分 / 推荐功能 3 分 / 可选功能 1 分，"
                    "角色得分需超过本级总分的 80%，且 12 个角色累计总分也需超 80%，"
                    "任一项不满足即不能评为该级。")))

    # ---------- ② 条文门槛关键词自查（只提示，不判定） ----------
    miss_all = sum(b["missing"] for b in ev.values())
    total = sum(b["total"] for b in ev.values())
    if miss_all:
        gaps = [f"{b['label']} {b['missing']}/{b['total']}"
                for b in ev.values() if b["missing"]]
        lack_units = [u for b in ev.values() for u in b["units"] if not u["matched"]]
        dims = sorted({d for b in ev.values() for d in b["missing_dims"]})
        msg = (f"{miss_all}/{total} 项条文门槛在材料里找不到关键词对应表述："
               + "、".join(gaps)
               + "。关键词只作自查定位，**不能据此判定该功能未实现**——"
                 "标准原文与医院写法差异很大，最终以 AI 逐条比对官方条文的结果与人工复核为准")
        if dims:
            msg += f"（数据质量维度未见：{'、'.join(dims[:6])}）"
        if scope == "option":
            msg += "。本次仅提交选择项分册，基本项/数据质量分册未提交，缺失属正常"
        evs = [Evidence(doc=f"{lib.get('short', '2025版')}标准", page=0,
                        snippet=f"{u['id']} {u['title']}", note=(u["quote"] or "")[:150])
               for u in lack_units[:maxev]]
        advices = []
        for u in lack_units:
            if u["advice"] and u["advice"] not in advices:
                advices.append(u["advice"])
        out.append(Finding(
            code="S9",
            title="[2025版] 条文门槛关键词自查",
            severity=INFO,
            message=msg,
            advice=(" ".join(advices[:2]) + " 建议按此清单在材料里补一句对应表述，"
                    "便于专家与 AI 定位。").strip(),
            evidence=evs, count=miss_all))

    ctx["stats"]["standard"] = "2025"
    ctx["stats"]["standard_name"] = lib.get("name", "")
    ctx["stats"]["standard_doc_no"] = lib.get("doc_no", "")
    ctx["stats"]["std2025"] = {
        "level": level, "gates_total": total, "gates_missing": miss_all,
        "categories": {k: {"label": v["label"], "total": v["total"],
                           "missing": v["missing"], "severity": v["severity"],
                           "missing_titles": v["missing_titles"]}
                       for k, v in ev.items()},
        "matrix_public": bool((lib.get("availability") or {}).get("matrix_public")),
        "items_imported": len(std2025.matrix_items(mat)),
        "items_source": (mat.get("source") or ""),
        "items_extractor": (mat.get("extractor") or ""),
        "items_note": (mat.get("note") or ""),
        "note": (lib.get("availability") or {}).get("note", ""),
        # 报告「指标要求对照」直接渲染这一份：本级原文 + 关键词匹配率（仅参考）
        "requirements": [{
            "code": it.get("code"), "role_no": it.get("role_no"),
            "role": it.get("role"), "project": it.get("project"),
            "level": it.get("level"), "content": it.get("content"),
            "dq": it.get("dq"), "page": it.get("page"),
            "ratio": (mx_ratio.get(it.get("code")) or (None, None))[0],
            "verdict": (mx_ratio.get(it.get("code")) or (None, None))[1],
        } for it in items],
        "matrix_stats": {k: mx.get(k) for k in
                         ("items_total", "covered", "partial", "missing")} if mx else {},
    }
    return out


def rule_s_std4s(ctx) -> list[Finding]:
    """《医院智慧服务分级评估标准体系（试行）》（4S）：出要求清单 + 佐证核验。

    与 2025 版（rule_s_std2025）的区别，都是原文规定、不能混：

    · **累计口径**。原文「评为某一级别必须达到前几级相应的要求」，申报 4 级要看
      1—4 级**全部**功能点（17 个项目共 161 条），不像 2025 版每级独立一条。
    · **有基本项/选择项，且按目标级认定**。附件2 给的是硬数字，可以直接算：
      4 级 = 基本项 9 个全部达标 + 选择项 8 个中至少 3 个达标 + 总分≥41。

    ⚠️ 这里**不查「材料有没有照抄标准原文」**
        试过沿 2025 版那套 4 字指纹命中率，在 4S 上没有任何区分力：材料一个项目
        只有 4~6 句话、要求却有 8~21 条功能点，逐条平均必然很低；实测 17 个项目
        全挤在 0.28~0.50，连照抄原句的那条也只有 0.27。第一次跑就把 17 个项目
        全报成「找不到对应表述」——纯噪声，已废弃。
        改查标准自己的评分因子（功能评分 × 有效应用范围评分）：

    | 查什么 | 判据 | 为什么能判 |
    |---|---|---|
    | 项目章节缺失 | 全文没有该项目标题 | 材料按 17 项目分节，缺节就是没交 |
    | 应用范围佐证 | 比例类无比例 / 有应用类无「有应用」 | 两项评分之一缺失，该项按 0 分计 |
    | 比例低于门槛 | 材料自述比例 < 基本项 80% / 选择项 50% | 数字是材料自己写的，可直接比对 |
    | 缺界面截图 | 章节内无图片 | 没有截图，功能无从佐证 |
    | 比例无统计区间 | 有比例但无「20XX年X月」 | 没区间，比例不可复核 |

    这些都是「材料里能指到具体句子」的问题，可复核、可整改；
    「功能是否真实现」仍交给 AI-2 与人工。
    """
    lib = ctx.get("std4s") or {}
    if not lib:
        return []
    level = int(ctx.get("level") or 0) or 4
    docs = ctx["docs"]
    mat = std4s.load_items()
    reqs = std4s.target_requirements(lib, mat, level)
    if not reqs:
        return []
    quota = std4s.quota_stats(lib, mat, level)
    an = std4s.analyze(lib, level, docs)
    rows = an["rows"]
    secs = an.get("sections") or {}
    cfg = ctx["cfg"]
    maxev = int(cfg["max_evidence"])
    out: list[Finding] = []

    pts_total = sum(len(r["points"]) for r in reqs)
    new_total = sum(len(r["new_at_level"]) for r in reqs)
    missing = [r for r in rows if not r["present"]]
    by_no = {r["no"]: r for r in rows}

    # ---------- ① 本级要求清单 ----------
    score_note = ""
    if quota.get("min_score") is not None:
        score_note = (f"；总分不得低于 {quota['min_score']} 分"
                      f"（按 0—5 级计分，17 个项目满分 {quota['score_full']} 分）")
    sel_note = ""
    if quota.get("option_total"):
        sel_note = (f"，选择项 {quota['option_total']} 个中至少 "
                    f"{quota['option_need']} 个达标")
    out.append(Finding(
        code="S0",
        title=f"[智慧服务] {level} 级要求：{len(reqs)} 个项目 / {pts_total} 个功能点",
        severity=INFO,
        message=(f"按官方附件3 还原，申报 {level} 级需满足 1—{level} 级全部要求："
                 f"17 个业务项目共 {pts_total} 个功能点（本级新增 {new_total} 个）。"
                 f"基本项 {quota['basic_count']} 个须**全部达标**（比例类项目应用≥80%）"
                 f"{sel_note}{score_note}。"
                 f"本批材料成节出现的项目 {len(secs)}/17 个。"),
        advice=("逐条对照报告「智慧服务 N 级要求对照」准备功能截图与实现方式说明。"
                "附件3 的「包括」要求其后所列功能**全部实现**、「如」至少实现 1 项，"
                "材料要按这个语义写全；比例类项目必须给出统计区间与分子分母。")))

    # ---------- ② 材料缺项 ----------
    if len(secs) < 5:
        out.append(Finding(
            code="S1a", title="[智慧服务] 材料未按 17 个项目组织",
            severity=INFO,
            message=(f"材料中只认出 {len(secs)} 个业务项目章节（共 17 个），"
                     f"无法判断是否缺项。智慧服务实证材料通常按诊前/诊中/诊后/"
                     f"全程/基础与安全五类、17 个业务项目分节组织，标题形如「1 诊疗预约」。"),
            advice="确认提交的是完整的智慧服务评级材料（而非某一分册或概要）；"
                   "若是分册，本次审核只覆盖已提交部分，缺项请不要当作材料问题。"))
    elif missing:
        sev = WARN if len(missing) <= 4 else INFO
        basic_nos = {b["no"] for b in (quota.get("basic") or [])}
        hit_basic = [m for m in missing if m["no"] in basic_nos]
        evs = [Evidence(doc=f"{lib.get('short', '智慧服务')}标准", page=0,
                        snippet=f"{m['no']:02d} {m['project']}",
                        note=(f"{m['category']} · {level} 级基本项（须全部达标）"
                              if m["no"] in basic_nos
                              else f"{m['category']} · {level} 级选择项"))
               for m in missing[:maxev]]
        msg = ("17 个业务项目里，以下项目在材料中**没有对应章节**："
               + "、".join(f"{m['no']} {m['project']}" for m in missing[:8])
               + ("…" if len(missing) > 8 else ""))
        if hit_basic:
            msg += (f"。其中 {'、'.join(str(m['no']) for m in hit_basic)} 是 {level} 级基本项，"
                    f"基本项要求全部达标，材料层面即已不可能通过。")
        elif sev == INFO:
            msg += "。缺项较多，可能是分批提交，请确认材料是否完整。"
        out.append(Finding(
            code="S1", title=f"材料中未见 {len(missing)} 个业务项目", severity=sev,
            message=msg,
            advice=("按标准顺序补齐每个项目的材料：要点说明 → 功能截图（含界面文字）→ "
                    "有效应用范围佐证（比例或“有应用”说明）。确实不涉及时写明"
                    "“本院不涉及”及理由，不能整条缺失。"),
            evidence=evs, count=len(missing)))

    # ---------- ③ 有效应用范围佐证 ----------
    # 只看**章节存在**的项目：章节都没有的项目，报「缺应用佐证」是废话，
    # 它会和 S1 撞车（同一项目被报两遍），最坏是把「缺章节」说成「基本项佐证缺失、
    # 材料层面已不可能通过」——这句话只能由 S1 说，且必须只说一次。
    pr = [r for r in rows if r["present"]]
    low_ratio = [r for r in pr if "low_ratio" in r["checks"]]
    no_ratio = [r for r in pr if "no_ratio" in r["checks"] and "apply_ok" not in r["checks"]]
    ratio_soft = [r for r in pr if "no_ratio" in r["checks"] and "apply_ok" in r["checks"]]
    no_apply = [r for r in pr if "no_apply" in r["checks"]]

    def _why(r: dict) -> str:
        return (r.get("apply_why") or "").replace("。", "")

    if no_ratio or low_ratio or no_apply:
        parts, evs = [], []
        if low_ratio:
            detail = "、".join(f"{r['no']} {r['project']}（{r['check_text']}）"
                               for r in low_ratio[:6])
            parts.append(f"**{len(low_ratio)} 个项目给出的应用比例低于门槛**：{detail}")
            for r in low_ratio[:maxev]:
                evs.append(Evidence(doc=docs[0].name if docs else "", page=(r["pages"] or [0])[0],
                                    snippet=(r.get("quote") or "")[:120],
                                    note=f"{r['project']}：材料自述 {r['check_text']}"))
        if no_ratio:
            parts.append(f"**{len(no_ratio)} 个比例类项目未给出可复核的应用比例**（这些项目"
                         f"按比例计分，缺数字即缺佐证）："
                         + "、".join(f"{r['no']} {r['project']}" for r in no_ratio[:6]))
            for r in no_ratio[:3]:
                evs.append(Evidence(doc=docs[0].name if docs else "",
                                    page=(r["pages"] or [0])[0],
                                    snippet=(r.get("apply_quote") or r.get("quote") or "")[:120],
                                    note=f"{r['project']}：{_why(r) or '未见「占…%」类比例表述'}"))
        if no_apply:
            detail = "；".join(f"{r['no']} {r['project']}（{_why(r)}）" for r in no_apply[:5])
            parts.append(f"**{len(no_apply)} 个项目章节里没有任何“在用”的证据**：{detail}")
            for r in no_apply[:3]:
                evs.append(Evidence(doc=docs[0].name if docs else "",
                                    page=(r["pages"] or [0])[0],
                                    snippet=(r.get("apply_quote") or "")[:120],
                                    note=f"{r['project']}：{_why(r)}"))
        out.append(Finding(
            code="S2", title="[智慧服务] 有效应用范围佐证不足",
            severity=WARN,
            message=("单个项目综合评分 = 功能评分 × 有效应用范围评分，应用范围这一项"
                     "缺失或低于门槛，该项目直接按低分计。" + "；".join(parts) + "。"),
            advice=("每个项目补一段可复核的应用范围说明：统计区间（如 2026 年 8—10 月）、"
                    "分子分母、比例数值；比例类项目基本项须≥80%、选择项须≥50%，"
                    "达不到就换项目或如实说明原因。只要求“有应用”的项目，"
                    "写清系统已投入实际应用并附使用量（月均/日均次数、办理例数等），"
                    "有截图也可与截图互相印证。"),
            evidence=evs[:maxev], count=len(no_ratio) + len(low_ratio) + len(no_apply)))
    elif ratio_soft:
        out.append(Finding(
            code="S2b", title="[智慧服务] 比例类项目只给了用量、未给比例",
            severity=INFO,
            message=(f"{len(ratio_soft)} 个按比例计分的项目写了实际使用量，但没写"
                     f"「占…%」："
                     + "、".join(f"{r['no']} {r['project']}（{_why(r)}）" for r in ratio_soft[:6])
                     + "。按标准，这类项目按实际比例计分，只有用量算不出得分。"),
            advice=("把用量补成比例：分子（使用系统的量）/ 分母（全部业务量）+ 统计区间。"
                    "例如「2026 年 8—10 月调查 12,600 人次，其中电子调查 8,420 人次，"
                    "占 66.83%」。"),
            evidence=[Evidence(doc=docs[0].name if docs else "",
                               page=(r["pages"] or [0])[0],
                               snippet=(r.get("apply_quote") or "")[:120],
                               note=f"{r['project']}：{_why(r)}") for r in ratio_soft[:3]],
            count=len(ratio_soft)))

    # ---------- ④ 缺界面截图 ----------
    no_shot = [r for r in rows if "no_shot" in r["checks"] and r["present"]]
    if no_shot:
        basic_shot = [r for r in no_shot if r["basic"]]
        sev = WARN if basic_shot else INFO
        out.append(Finding(
            code="S3", title=f"{len(no_shot)} 个项目章节内无界面截图", severity=sev,
            message=("以下项目只有文字说明、没有界面截图，功能无法佐证："
                     + "、".join(f"{r['no']} {r['project']}" for r in no_shot[:8])
                     + ("…" if len(no_shot) > 8 else "")
                     + (f"。其中 {'、'.join(str(r['no']) for r in basic_shot)} 为基本项。"
                        if basic_shot else "。")),
            advice=("每个项目至少一张能看清菜单路径、列表字段与操作结果的界面截图，"
                    "配一句「图 x-y 说明」；只写实现方式说明、不截图的，专家无法核对。"),
            evidence=[Evidence(doc=docs[0].name if docs else "", page=(r["pages"] or [0])[0],
                               note=f"{r['project']}：该章节未见图片")
                      for r in no_shot[:maxev]],
            count=len(no_shot)))

    # ---------- ⑤ 比例缺统计区间（提示） ----------
    no_period = [r for r in rows if "no_period" in r["checks"]]
    if no_period:
        out.append(Finding(
            code="S4", title=f"{len(no_period)} 个项目的应用比例缺统计区间",
            severity=INFO,
            message=("以下项目给了比例但没写统计区间，比例无法复核："
                     + "、".join(f"{r['no']} {r['project']}（{r['check_text']}）"
                                 for r in no_period[:8])),
            advice="比例后面补上区间与口径，如「2026 年 8—10 月，门诊预约 255,973 人次 / "
                   "总预约 412,860 人次，占 62%」；考察时按申报前 3 个月取数。",
            count=len(no_period)))

    ctx["stats"]["standard"] = "4s"
    ctx["stats"]["standard_name"] = lib.get("name", "")
    ctx["stats"]["standard_doc_no"] = lib.get("doc_no", "")
    ctx["stats"]["std4s"] = {
        "level": level,
        "standard_name": lib.get("name", ""),
        "doc_no": lib.get("doc_no", ""),
        "issued": lib.get("issued", ""),
        "source": lib.get("source", ""),
        "source_url": lib.get("source_url", ""),
        "scope_note": lib.get("scope_note", ""),
        "quota": {k: quota.get(k) for k in
                  ("level", "basic_count", "option_count", "basic_need", "option_need",
                   "option_total", "min_score", "score_full", "match_quota", "content",
                   "basic", "option")},
        "points_total": pts_total, "new_points_total": new_total,
        "requirements": [{
            "no": r["no"], "category": r["category"], "project": r["project"],
            "basic": r["basic"], "apply": r["apply"], "apply_type": r["apply_type"],
            "goal": r["goal"], "levels": r["levels"],
            "points": r["points"], "new_at_level": r["new_at_level"],
            "present": by_no[r["no"]]["present"],
            "pages": by_no[r["no"]]["pages"], "imgs": by_no[r["no"]]["imgs"],
            "pct_best": by_no[r["no"]]["pct_best"],
            "threshold": by_no[r["no"]]["threshold"],
            "checks": by_no[r["no"]]["checks"],
            "check_text": by_no[r["no"]]["check_text"],
            # 佐证是怎么判出来的（报告/Excel 里要写清楚，否则「已应用」成了一句空话）
            "apply_kind": by_no[r["no"]].get("apply_kind", ""),
            "apply_why": (by_no[r["no"]].get("apply_why", "")
                          if r["apply_type"] != "ratio" or "apply_ok" in by_no[r["no"]]["checks"]
                          else ""),
            "apply_quote": by_no[r["no"]].get("apply_quote", ""),
            "quote": by_no[r["no"]].get("quote", ""),
        } for r in reqs],
        "presence": {"found": sorted(secs), "organized": len(secs) >= 5,
                     "missing": [{"no": m["no"], "project": m["project"],
                                  "category": m["category"]} for m in missing],
                     "total": len(rows),
                     "ratio": round(len(secs) / max(1, len(rows)), 3)},
        "checks": {"no_ratio": len(no_ratio), "low_ratio": len(low_ratio),
                   "no_apply": len(no_apply), "no_shot": len(no_shot),
                   "no_period": len(no_period), "missing_section": len(missing)},
        "method": lib.get("method") or {},
        "notes": lib.get("notes") or [],
        "counts": lib.get("counts") or {},
        "verify": lib.get("verify") or {},
    }
    return out


def rule_f_stats(ctx) -> list[Finding]:
    docs = ctx["docs"]
    parts = [f"{d.name}：{d.page_count} 页，OCR 页 {d.ocr_pages}"
             + (f"（含 {d.ocr_only_pages} 页纯图识别）" if d.ocr_only_pages else "")
             for d in docs]
    ctx["stats"]["volumes"] = parts
    ctx["stats"]["total_pages"] = sum(d.page_count for d in docs)
    ctx["stats"]["ocr_pages"] = sum(d.ocr_pages for d in docs)
    ctx["stats"]["ocr_only_pages"] = sum(d.ocr_only_pages for d in docs)
    ctx["stats"]["empty_pages"] = sum(1 for d in docs for p in d.pages if p.char_count == 0)
    return []


# 这些规则是**电子病历实证材料**的组织规范，对智慧服务（4S）不适用：
#   A1 三册齐全 —— 4S 不分基本项/选择项/数据质量三册（项目自身分基本项/选择项）
#   C6 关联标识 —— 服务类界面不落病案号/申请单号，脱敏后本就无号可串
#   D1/D2/D3/D4 —— 申请单号、病案号、价表、参考范围都是病历数据类要求
#   E2/E3/E4 —— 22 个闭环场景、危急值、非数据产生科室共享，都是电子病历侧
# 硬套只会把合格材料判成"必改"。E1（条款库覆盖）已在函数内按 mode=4s 让行。
NOT_FOR_4S = {
    "rule_a_volumes", "rule_b_structure", "rule_c_link_id",
    "rule_d_apply_no", "rule_d_mrn", "rule_d_price", "rule_d_reference_range",
    "rule_e_scenes", "rule_e_critical_value", "rule_e_share_dept",
}


ALL_RULES = [
    rule_a_volumes, rule_a_pages, rule_a_cover, rule_a_toc,
    rule_b_structure,
    rule_c_fullscreen, rule_c_hospital, rule_c_timestamp, rule_c_test_account,
    rule_c_privacy, rule_c_link_id, rule_c_env, rule_c_resolution,
    rule_d_apply_no, rule_d_mrn, rule_d_price, rule_d_reference_range, rule_d_stat_period,
    rule_e_clause_lib, rule_e_scenes, rule_e_critical_value, rule_e_share_dept, rule_e_empty_values,
    rule_s_std2025,
    rule_s_std4s,
    rule_f_draft, rule_f_stats,
]


def run_all(ctx) -> list[Finding]:
    out: list[Finding] = []
    std = (ctx.get("stats") or {}).get("standard") or "2025"
    skip = NOT_FOR_4S if std == "4s" else set()
    for rule in ALL_RULES:
        if rule.__name__ in skip:
            continue
        try:
            res = rule(ctx) or []
            out.extend(res)
        except Exception as e:  # 单条规则失败不影响整体
            out.append(Finding(code="ERR", title=f"规则 {rule.__name__} 执行异常",
                               severity=INFO, message=f"{type(e).__name__}: {e}",
                               advice="该条规则未参与判定，结论中已排除。"))
    order = {BLOCKER: 0, WARN: 1, INFO: 2}
    if skip:
        # 报告里要能看见「哪些检查项本次没跑」，否则「没报问题」会被误读成"没问题"
        ctx["stats"]["rules_skipped"] = sorted(skip)
    out.sort(key=lambda f: (order.get(f.severity, 3), -f.count))
    return out
