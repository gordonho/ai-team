# -*- coding: utf-8 -*-
"""C5c「患者姓名未脱敏」的回归用例（纯函数，不依赖真实材料）。

锁住两条边界：
  · 遮蔽写法（张*、张**、张某某、张X、OCR 把 ** 读成 凵/」）**不得**报——误报会让
    每张截图都"未脱敏"，C5c 立刻变成噪声被忽略；
  · 完整姓名（张伟、王小明、欧阳娜娜）**必须**报，且不能在「性别/年龄」处把字段名
    吃进姓名（`姓名：王小明性别男` 曾切出「王小明性」）。
  · 「医生姓名/操作员姓名/联系人姓名」是其它角色，不是患者隐私，跳过。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.rules import patient_names_in  # noqa: E402

MUST_HIT = [
    "姓名：张伟 性别：男",
    "姓名:李四",
    "患者姓名：欧阳娜娜",
    "病人姓名：周杰",
    "姓名：王小明性别男",
    "姓名：李娜 女 32岁",
    "姓名：张伟性别：男年龄：55岁",
    "患者姓名 刘洋 病案号",
]

MUST_NOT_HIT = [
    "姓名：张**",                 # 已是遮蔽写法
    "姓名：张某某",
    "姓名：陈* ",
    "姓名：赵",                   # 单字：OCR 把「张**」读成「张」时的形态
    "姓名．张」性别．男年龄：55岁",   # 」是 ** 的 OCR 残字
    "姓名：虎凵性别男年龄：55岁",     # 凵 同上
    "姓名：沈凵性别：男",
    "姓名 性别 年龄 科室",         # 只有表头，没有值
    "姓名：",                     # 标签后为空
    "姓名查询",                   # 界面词不是人名
    "姓名列表",
    "姓名：测试",                 # 测试痕迹归 C4
    "患者姓名就诊类型",             # 「就诊」是字段名
    "医生姓名：王强",              # 医护署名，不是患者
    "审核人姓名：赵敏",
    "联系人／监护人姓名：钱进",
]


def main() -> int:
    bad = []
    for c in MUST_HIT:
        got = patient_names_in(c)
        if not got:
            bad.append(("应报未报", c, got))
    for c in MUST_NOT_HIT:
        got = patient_names_in(c)
        if got:
            bad.append(("不应报却报", c, got))
    if bad:
        for kind, c, got in bad:
            print(f"FAIL {kind}: {c!r} -> {got}")
        return 1

    # 姓名不得把后面的字段名吃进去
    assert patient_names_in("姓名：王小明性别男") == ["王小明"]

    print(f"全部通过：{len(MUST_HIT)} 条完整姓名必报，{len(MUST_NOT_HIT)} 条遮蔽/界面词必不报。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
