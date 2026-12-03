# -*- coding: utf-8 -*-
"""最小反例回归用例（两条，各锁一个历史误判）。

「最小反例」= 能复现历史 bug 的最短输入。这里把它固化下来，防止以后的
「放宽/收窄」把规则改回去。**反例都放在正向修复的对侧**：

  4S   修复方向是「放宽」——不再要求材料出现「有应用」三个字。
       那么反例就必须是「看着像应用、其实没有应用」的写法：
       只有统计区间、只有计划、只有功能描述、自述未应用。
       这四种一旦被判成「已应用」，报告就会放过一个真缺佐证的项目。

  2025 修复方向是「收窄」——「测试」这个泛词不再单独定罪。
       那么反例就必须是「真正的测试账号痕迹」：
       它必须仍然被判成 BLOCKER，否则一份带测试账号的材料会被放行。

用法：python tests/test_min_cases.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import rules, std4s  # noqa: E402
from core.models import Doc, Line, Page, Word  # noqa: E402


def _line(text: str, i: int) -> Line:
    y = 100.0 + i * 20
    return Line(text, 72, y, 500, y + 18, [Word(text, 72, y, 500, y + 18)])


def _doc(*texts: str) -> Doc:
    """最小文档：一页、每行一条文本。"""
    return Doc(name="最小反例.pdf", path="",
               pages=[Page(index=1, width=595, height=842,
                           lines=[_line(t, i) for i, t in enumerate(texts)])])


def check(cond: bool, msg: str, fail: str = "") -> None:
    if not cond:
        raise AssertionError(fail or msg)
    print(f"  ok  {msg}")


# --------------------------------------------------------------- 4S 应用范围佐证

# 反例：这些写法**不能**算「已应用」——标准的「并有应用」指的是真的在用
REJECT = [
    ("只写统计区间", "有效应用范围说明：2026 年 8—10 月。", "none"),
    ("只写建设计划", "有效应用范围说明：拟于 2027 年上线急救衔接模块。", "plan"),
    ("只写功能描述", "有效应用范围说明：系统提供短信、APP、微信三渠道推送。", "none"),
    ("自述尚未开展", "有效应用范围说明：本院尚未开展该项应用。", "none"),
]

# 对照：放宽之后必须认可的两种真佐证，别把修复又改回去
ACCEPT = [
    ("给出应用量", "有效应用范围说明：2026 年 8—10 月，日均接收 42 例。", "usage"),
    ("明确已上线", "有效应用范围说明：全院 42 个病区已上线运行。", "strong"),
]


def test_4s_apply_evidence() -> None:
    print("[4S] 应用范围佐证：最小反例")
    for name, text, kind in REJECT:
        got = std4s.apply_evidence(text, "flag")
        check(not got["ok"] and got["kind"] == kind,
              f"{name} → 判为未应用（{got['why']}）",
              f"反例不成立——{name} 被判成已应用（kind={got['kind']}，why={got['why']}）")

    for name, text, kind in ACCEPT:
        got = std4s.apply_evidence(text, "flag")
        check(got["ok"] and got["kind"] == kind,
              f"对照通过——{name} → {got['why']}",
              f"对照失败——{name} 应判已应用（{kind}），实际 ok={got['ok']} why={got['why']}")


def test_4s_integration() -> None:
    """走 analyze 真实入口：项目 2「急救衔接」是 flag 类（原文「并有应用」）。"""
    print("[4S] 应用范围佐证：最小材料集成")
    lib = std4s.load()

    def row_for(body: str) -> dict:
        res = std4s.analyze(lib, 4, [_doc("2 急救衔接", body)])
        return next(r for r in res["rows"] if int(r["no"]) == 2)

    bad = row_for("有效应用范围说明：2026 年 8—10 月。")
    check(bad["present"] and "no_apply" in bad["checks"],
          f"反例通过——只有统计区间的急救衔接被判「{bad['check_text']}」",
          f"反例不成立——只有统计区间的急救衔接被判为有应用佐证（{bad['check_text']}）")
    check(bad["check_text"] == "未给出",
          "结论文案为「未给出」",
          f"结论文案应为「未给出」，实际「{bad['check_text']}」")

    good = row_for("有效应用范围说明：2026 年 8—10 月，月均接收 1,260 例。")
    check("no_apply" not in good["checks"] and good["check_text"] == "已应用（用量佐证）",
          f"对照通过——给了用量判「{good['check_text']}」",
          f"对照失败——给了用量却被判缺佐证（{good['check_text']}）")


# --------------------------------------------------------------- 2025 测试痕迹 C4

def _c4(*lines: str):
    ctx = {"cfg": dict(rules.DEFAULT_CFG), "docs": [_doc(*lines)]}
    return rules.rule_c_test_account(ctx)


def test_c4_real_trace() -> None:
    print("[2025] 测试账号痕迹：最小反例")
    cases = [
        ("账号字段值为测试", "操作员：测试"),
        ("患者姓名是测试", "患者姓名：测试"),
        ("显式测试账号", "测试账号 test01，演示环境使用，未接入生产。"),
        ("测试科室数据", "测试科室：内分泌科，测试数据 12 条。"),
    ]
    for name, line in cases:
        found = _c4(line)
        check(bool(found) and found[0].code == "C4" and found[0].severity == "blocker",
              f"{name} → C4 必改（{line}）",
              f"反例不成立——{name} 未被判为测试痕迹（材料会被误放行）")
        check(found[0].evidence[0].snippet == line,
              f"{name} → 证据摘录原样回带",
              f"证据摘录应原样回带：{line}")

    print("[2025] 测试账号痕迹：专业表述对照（不得命中）")
    quiet = [
        "本次安全等测评采用访谈、核查和测试等测评方法。",   # OCR 常把「等保测评」读成「等测评」
        "每季度组织漏洞扫描与渗透测试，报告归档备查。",
        "测试环境部署在独立网段，与生产环境物理隔离。",
        "测试数据已清理，材料中不含测试账号。",
    ]
    for line in quiet:
        check(not _c4(line),
              f"对照通过——专业表述未误判：{line}",
              f"对照失败——专业表述被判成测试痕迹：{line}")


def main() -> int:
    test_4s_apply_evidence()
    test_4s_integration()
    test_c4_real_trace()
    print("\n全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
