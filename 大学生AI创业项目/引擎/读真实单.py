# -*- coding: utf-8 -*-
"""读真实高校报销单：先判代，再分段。

这条路不追求「什么单子都能读」，追求的是「读不懂就明说」：
结构对得上就出数，对不上就说缺哪一段，绝不猜列义。
"""
import xlrd
from decimal import Decimal

import 分段


def _装(sheet):
    return [[sheet.cell_value(r, c) for c in range(sheet.ncols)] for r in range(sheet.nrows)]


def 分析(路径, 表名=None):
    """返回 dict：代号 / 键值 / 行程 / 费用行 / 总计核对 / 缺口说明"""
    wb = xlrd.open_workbook(路径)
    sh = wb.sheet_by_name(表名) if 表名 else wb.sheet_by_index(0)
    表 = _装(sh)

    代号 = 分段.判代(表)
    缺 = []
    if 代号 is None:
        缺.append("判不出是哪一代：既没有「出差人职称」，也没有「差旅费小计」")

    行程头, 行程列 = 分段.找行程段(表)
    费用头, 费用列 = 分段.找费用段(表, 行程头 or 0)
    截至 = 行程头 if 行程头 is not None else (费用头 if 费用头 is not None else len(表))
    键值 = 分段.抽竖向键值(表, 截至)
    费用行 = 分段.抽费用行(表, 费用头, 费用列) if 费用头 is not None else []
    行程 = 分段.抽行程数据(表, 行程头, 行程列) if 行程头 is not None else {}

    旧小计 = 分段.抽旧版小计(表) if 代号 == "旧版" else []

    if 代号 != "旧版":
        if 行程头 is None:
            缺.append("找不到行程段（要有「出发城市」「到达城市」同处一行）")
        if 费用头 is None:
            缺.append("找不到费用段（要有「人数」「天数」同列，且下面跟着费用科目）")
    else:
        if not 旧小计:
            缺.append("找不到小计区（需有「差旅费小计」行 + 科目行 + 张数/金额行）")
        缺.append("旧版手工单整单无级别信息，档位无法判定——这是模板缺陷，不是解析缺陷")
    if 代号 == "新版" and "出差人职称" not in 键值 and "职务职称" not in 键值:
        缺.append("「出差人职称」为空——空模板正常，已填的单子若仍为空则无法定档位")

    总, 明细, 一致 = 分段.核对总计(表, 费用头, 费用行) if 费用头 is not None else (None, Decimal("0"), None)

    return {
        "表名": sh.name,
        "代号": 代号,
        "键值": 键值,
        "行程列": 行程列,
        "费用行": 费用行,
        "行程": 行程,
        "旧版小计": 旧小计,
        "总计": 总,
        "明细合计": 明细,
        "总计一致": 一致,
        "缺口": 缺,
    }


def 报告(结果):
    """人看的报告。空模板会全部显示为「未填」，不是「读不懂」。"""
    行 = [f"[{结果['表名']}] 代号：{结果['代号'] or '未知'}"]
    kv = 结果["键值"]
    if kv:
        for k, v in kv.items():
            行.append(f"  {k}：{v}")
    else:
        行.append("  单据级字段：未填（空模板的正常状态）")
    if 结果.get("旧版小计"):
        有值 = [r for r in 结果["旧版小计"] if r["金额"] is not None]
        if 有值:
            for r in 有值:
                行.append(f"  {r['科目']}：{r['张数']} 张 · {r['金额']} 元")
        else:
            行.append(f"  小计科目已识别 {len(结果['旧版小计'])} 项（交通费/旅馆费/邮费及长途电话费/会议费/其它费用），金额均未填")
    if 结果["费用行"]:
        有金额 = [r for r in 结果["费用行"] if r["金额"] is not None]
        if 有金额:
            for r in 有金额:
                行.append(f"  {r['科目']}：人数 {r['人数']} · 天数 {r['天数']} · 金额 {r['金额']}")
        else:
            行.append(f"  费用科目已识别 {len(结果['费用行'])} 项，金额均未填")
    if 结果["总计一致"] is False:
        行.append(f"  ⚠ 总计 {结果['总计']} ≠ 明细合计 {结果['明细合计']}，差 {结果['总计'] - 结果['明细合计']}")
    elif 结果["总计一致"] is True:
        行.append(f"  ✓ 总计 {结果['总计']} = 明细合计")
    for g in 结果["缺口"]:
        行.append(f"  · {g}")
    return "\n".join(行)


if __name__ == "__main__":
    import sys
    路径 = sys.argv[1]
    wb = xlrd.open_workbook(路径)
    目标 = sys.argv[2] if len(sys.argv) > 2 else wb.sheet_names()[0]
    print(报告(分析(路径, 目标)))
