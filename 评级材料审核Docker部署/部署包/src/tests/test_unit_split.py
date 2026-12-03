# -*- coding: utf-8 -*-
"""回归：说明文字 / 图片标题 / 截图 OCR 三段必须分开。

背景（真实误报）：材料把截图排在前、图注写在截图下方，申报人的「具体实现方式」
在另一栏。旧逻辑把图注和页眉一起拼进 u['text'] 送 AI，模型看到图注
「图 1-1 患者主索引界面」就判「说明只复述界面标题」，整条结论是假的。

本用例锁三件事：
  1. u['text'] 只含「具体实现方式」段，不含表头、要求原文、页眉、图注、OCR 字；
  2. 图注进 u['caps']、截图字进 u['ocr']，AI-1 提示词里三者分区标注；
  3. 没有说明段的条款块不送 AI（旧逻辑就会拿图注去判），报告里的证据只从说明里摘。

运行：python tests/test_unit_split.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import ai_rules as A
from core.models import Doc, ImageBox, Line, Page


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print(f"  ok  {msg}")


def ln(text: str, y: float, x0: float = 40.0, x1: float = 800.0) -> Line:
    return Line(text=text, x0=x0, y0=y, x1=x1, y1=y + 12)


def page(index: int, lines: list[Line], images: list[ImageBox] = None,
         source: str = "text") -> Page:
    return Page(index=index, width=842.0, height=595.0, lines=lines,
                images=images or [], source=source)


HEAD = "某某市第一人民医院智慧服务分级评估三级基本项实证材料"


def build_doc() -> Doc:
    """条款 01.01.3 有说明；条款 02.01.3 只有截图和图注。"""
    p1 = page(1, [
        ln(HEAD, 20, 284, 557),
        ln("第1 页", 563, 405, 437),
        ln("01.01.3 诊前服务-诊疗预约", 44),
        ln("序号", 60), ln("项目代号", 60, 60, 120), ln("系统功能评估内容", 60, 130, 300),
        ln("（1）患者使用自有移动设备及PC 设备，在线完成身份注册，患者线上身份注册信息与院内患者信息联通；", 78),
        ln("具体实现方式：我院以患者ID 作为唯一标识，小程序、官网、自助机三渠道建档，信息回传HIS，与院内信息保持一致。", 96),
        ln("具体示例说明如下：1）患者在小程序建档后，HIS 可按患者ID 查得同一档案（见图01.01.3 1-1）。", 112),
        ln("实证截图：", 130),
    ])
    p2 = page(2, [
        ln(HEAD, 20, 284, 557),
        ln("第2 页", 563, 405, 437),
        ln("01.01.3 1-1 本院患者主索引中全局唯一的患者ID 作为系统中的统一标识，确保线上线下身份信息实时匹配与联通", 483, 120, 720),
        ln("门诊收费·主索引查询", 55, 100, 300),
        ln("科室：门诊收费处", 60, 480, 600),
    ], images=[ImageBox(36, 38, 806, 471)], source="text+ocr")
    p3 = page(3, [
        ln(HEAD, 20, 284, 557),
        ln("第3 页", 563, 405, 437),
        ln("02.01.3 诊中服务-标识与导航", 44),
        ln("具体实现方式：院内导航系统提供科室位置查询与到检提醒，患者可在小程序查看。", 62),
    ])
    p4 = page(4, [
        ln(HEAD, 20, 284, 557),
        ln("第4 页", 563, 405, 437),
        ln("02.01.3 2-1 患者在移动端查看就诊到检、剩余号源、候诊信息与取药信息的界面截图", 483, 120, 720),
    ], images=[ImageBox(36, 38, 806, 471)], source="text+ocr")
    p5 = page(5, [
        ln(HEAD, 20, 284, 557),
        ln("第5 页", 563, 405, 437),
        ln("02.01.3 2-2 患者在移动端查看静态室内地图与科室位置的界面截图", 483, 120, 720),
    ], images=[ImageBox(36, 38, 806, 471)], source="text+ocr")
    p6 = page(6, [
        ln(HEAD, 20, 284, 557),
        ln("第6 页", 563, 405, 437),
        ln("02.01.3 2-3 患者在移动端查看检查到检与抽血到检状态的界面截图", 483, 120, 720),
    ], images=[ImageBox(36, 38, 806, 471)], source="text+ocr")
    p7 = page(7, [
        ln(HEAD, 20, 284, 557),
        ln("第7 页", 563, 405, 437),
        ln("03.01.3 诊后服务-满意度调查与投诉反馈", 44),
    ])
    p8 = page(8, [
        ln(HEAD, 20, 284, 557),
        ln("第8 页", 563, 405, 437),
        ln("03.01.3 1-1 患者在移动端填写满意度调查问卷并提交后系统记录提交时间与问卷内容的界面截图", 483, 120, 720),
    ], images=[ImageBox(36, 38, 806, 471)], source="text+ocr")
    return Doc(name="测试材料.pdf", path="",
               pages=[p1, p2, p3, p4, p5, p6, p7, p8], page_count=8)


class FakeClient:
    """记录提示词，固定返回「敷衍」，用于检查提示词分区与证据来源。"""

    def __init__(self, reply: dict = None):
        self.prompts: list[str] = []
        self.reply = reply or {"restate": True, "score": 0, "low_text": False,
                               "reason": "只有一句已实现", "evidence": "系统已实现该功能"}

    def chat_json(self, prompt, system="", max_tokens=0, retries=1):
        self.prompts.append(prompt)
        return dict(self.reply)

    def map_concurrent(self, items, fn):
        return [fn(x) for x in items]


def test_segments() -> None:
    print("[单元切分] 说明/图注/截图OCR 三段分离")
    units = A._build_units({"docs": [build_doc()]})
    check(len(units) == 3, f"应切出 3 个条款单元，实际 {len(units)}")

    u = units[0]
    check(u["text"].startswith("我院以患者ID"), f"说明应从正文起（标签已剥离）：{u['text'][:30]}")
    for junk in ("序号", "项目代号", "（1）患者使用自有移动设备", HEAD, "第1 页", "实证截图"):
        check(junk not in u["text"], f"说明里不应混入「{junk[:18]}」")
    check("本院患者主索引中全局唯一的患者ID" not in u["text"],
          "图片标题不得进入说明文字（说明里「见图01.01.3 1-1」这类引用属正常行文）")
    check("门诊收费" not in u["text"], "截图里的 OCR 字不得进入说明文字")

    check("01.01.3 1-1" in u["caps"], "图片标题应归入 caps")
    check("门诊收费" in u["ocr"], "截图内的行应归入 ocr")
    check(HEAD not in u["ocr"] and "第2 页" not in u["ocr"], "页眉页脚不得混进 ocr")

    only_cap = units[-1]
    check(only_cap["text"] == "", "只有图注的条款块不应凭空产生说明文字")


def test_prompt_and_evidence() -> None:
    print("[AI-1] 提示词分区 + 证据只从说明摘")
    units = A._build_units({"docs": [build_doc()]})
    cfg: dict = {}
    c = FakeClient()
    found = A.ai_explain_quality(units, c, cfg)

    check(len(c.prompts) == 2, f"应送 2 个有说明的条款块，实际 {len(c.prompts)}")
    check(cfg.get("_ai1_no_note") == 1, f"应记录 1 个无说明条款块，实际 {cfg.get('_ai1_no_note')}")

    pr = c.prompts[0]
    note_block = pr.split("【截图下方的图片标题】")[0]
    cap_block = pr.split("【截图下方的图片标题】")[1].split("【截图界面上识别出的文字】")[0]
    check("具体实现方式" in note_block, "说明段应包含「具体实现方式」原文")
    check("本院患者主索引中全局唯一的患者ID" not in note_block, "图片标题不得出现在说明段")
    check("本院患者主索引中全局唯一的患者ID" in cap_block, "图片标题应出现在单独标注的图注段")
    check("不是" in cap_block and "不得作为" in cap_block, "图注段需明示「不是说明、不得作判断依据」")

    check(len(found) == 2 and all(f.code == "AI-1" for f in found),
          f"应产出 2 条 AI-1（对应 2 个有说明的条款块），实际 {len(found)}")
    ev = found[0].evidence[0]
    check(ev.snippet == "系统已实现该功能", f"证据应原样摘录说明原文，实际「{ev.snippet}」")
    check(ev.note == "说明原文", f"证据标注应为「说明原文」，实际「{ev.note}」")


def test_missing_note_not_judged() -> None:
    print("[AI-1] 无说明段不判（旧逻辑会拿图注判敷衍）")
    doc = build_doc()
    # 把第一个条款的说明段删掉，只留图注和截图 —— 模拟「说明在别处、这页只有图」的材料
    doc.pages[0].lines = [l for l in doc.pages[0].lines
                          if "具体实现方式" not in l.text and "具体示例说明" not in l.text]
    units = A._build_units({"docs": [doc]})
    cfg: dict = {}
    c = FakeClient()
    found = A.ai_explain_quality(units, c, cfg)
    check(len(c.prompts) == 1, f"只应送仍有说明的那 1 个条款块，实际 {len(c.prompts)}")
    check(all("01.01.3" not in pr.split(chr(10))[0] for pr in c.prompts),
          "没有说明段的 01.01.3 不应被送去判「说明敷衍」")
    check(all(f.clause != "01.01.3" for f in found), "01.01.3 不应产出「说明敷衍」结论")


def main() -> None:
    test_segments()
    test_prompt_and_evidence()
    test_missing_note_not_judged()
    print("\n全部通过")


if __name__ == "__main__":
    main()
