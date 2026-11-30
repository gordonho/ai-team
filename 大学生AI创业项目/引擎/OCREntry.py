# -*- coding: utf-8 -*-
"""图片 → 判定结论。把 OCR、表格对齐、分段解析、判定引擎串起来。

设计原则（来自这轮实测）：
① 每一层读不懂都要明说，不许静默补默认值；
② 图像质量先判，糊到读不出就直接让用户重拍，不硬解；
③ OCR 读出来的字不纠正，对不上锚点就进缺口。
"""
from pathlib import Path

import OCR
import OCR到表格
import 分段
import 接入真实单


def 倾斜角(块):
    """用同一行文本块的 y 差估计倾斜（度）。估不出返回 None。"""
    if len(块) < 8:
        return None
    排 = sorted(块, key=lambda t: t[2])
    对 = []
    for a, b in zip(排, 排[1:]):
        dx = b[1] - a[1]
        dy = b[2] - a[2]
        # 同一物理行内的相邻块：横向位移 800–2500，纵向位移随倾斜角变化
        if 800 <= abs(dx) <= 2500 and abs(dy) <= 0.25 * abs(dx):
            对.append(dy / dx)
    if len(对) < 3:
        return None
    对.sort()
    中 = 对[len(对) // 2]
    import math
    return math.degrees(math.atan(中))


def 读图(路径):
    """返回 {"结果"(读真实单.分析 同形), "缺口", "清度", "诊断", "后端"}"""
    缺口 = []
    try:
        r = OCR.识别(路径)
    except Exception as e:
        return None, [("OCR", f"识别失败：{e}")]

    缺口 = [("识别质量", g) for g in r["告警"]]

    表, 诊断 = OCR到表格.转表(r["块"])
    清度 = OCR到表格.看清度(表)
    if 清度["可疑占比"] > 0.25:
        缺口.append(("图像质量",
                     f"可疑字符占 {清度['可疑占比']:.0%}，图可能太糊或光线太差，建议重拍"))

    # 图歪了，OCR 的行会整体倾斜，归行归列都会错位。
    # 实测：1.5 度仍能正确归列，+7 度（实测估到 1.6 度）就完全散架。
    # 门槛定 1.55：既拦住真歪的图，又不误伤手持正常拍摄的样本。
    角 = 倾斜角(r["块"])
    if 角 is not None and abs(角) > 1.55:
        缺口.append(("图像倾斜",
                     f"整张图倾斜约 {角:.1f} 度，行列对不齐，建议摆正后重拍或扫描"))

    # 复用分段解析：OCR 转出来的二维表和真实 Excel 表结构一致
    代号 = 分段.判代(表)
    if 代号 is None:
        缺口.append(("结构识别",
                     "读到的文字里既没有「出差人职称」也没有「差旅费小计」，"
                     "无法判断这是哪一代报销单"))

    行程头, 行程列 = 分段.找行程段(表)
    费用头, 费用列 = 分段.找费用段(表, 行程头 or 0)

    # OCR 会把「出发日期 出发城市」挤进一格，所以锚点要比 Excel 宽松：
    # 允许一格里出现多个表头词。
    文字 = "".join(c for row in 表 for c in row)
    缺锚 = []
    if 行程头 is None and "出发城市" not in 文字:
        缺锚.append("行程段（找「出发城市」）")
    if 费用头 is None and not any(k in 文字 for k in ("住宿费", "伙食补助", "交通补助")):
        缺锚.append("费用段（找「住宿费/伙食补助」）")
    for m in 缺锚:
        缺口.append(("分段定位", f"图上找不到{m}，OCR 可能漏读或角度太偏"))

    结果 = {
        "表名": Path(路径).name,
        "代号": 代号,
        "键值": 分段.抽竖向键值(表, 行程头 if 行程头 is not None else len(表)),
        "行程": 分段.抽行程数据(表, 行程头, 行程列) if 行程头 is not None else {},
        "费用行": 分段.抽费用行(表, 费用头, 费用列) if 费用头 is not None else [],
        "旧版小计": 分段.抽旧版小计(表) if 代号 == "旧版" else [],
        "总计": None, "明细合计": None, "总计一致": None,
        "缺口": [g[1] for g in 缺口],
    }
    if 费用头 is not None:
        总, 明, 一致 = 分段.核对总计(表, 费用头, 结果["费用行"])
        结果.update({"总计": 总, "明细合计": 明, "总计一致": 一致})

    return {"结果": 结果, "缺口": 缺口, "清度": 清度, "诊断": 诊断, "后端": r["后端"]}, []


def 判定(路径, 参数):
    """图片 → 判定结论 + 缺口。"""
    包, 错 = 读图(路径)
    if 包 is None:
        return {"结论": [], "缺口": 错, "结果": None}

    结果 = 包["结果"]
    缺口 = list(包["缺口"])

    # OCR 读出来的字一律不纠正
    单, 翻缺口 = 接入真实单.翻译(结果, 参数)
    缺口 += 翻缺口
    缺口 += 接入真实单.总数核对(结果)

    if not 单.票据:
        缺口.append(("票据明细", "图里没有任何可判定的金额，判定未执行"))
        return {"结论": [], "缺口": 缺口, "结果": 结果, "包": 包}

    import check
    from decimal import Decimal
    from 参数残缺 import 参数完整性
    参 = check.参数表(
        住宿限额={(k.split("|")[0], k.split("|")[1]): Decimal(str(v))
                  for k, v in (参数.get("住宿限额") or {}).items()},
        地区分类=参数.get("地区分类") or {},
        伙食标准=None if 参数.get("伙食标准") is None else Decimal(str(参数["伙食标准"])),
        市内交通标准=None if 参数.get("市内交通标准") is None else Decimal(str(参数["市内交通标准"])),
        报销时限天数=参数.get("报销时限天数"),
        网约车口径=参数.get("网约车口径"),
        职级映射=参数.get("职级映射") or {},
    )
    结论 = check.校验(单, 参)
    return {"结论": 结论, "缺口": 缺口 + 参数完整性(参).检查(),
            "结果": 结果, "包": 包, "单": 单}


if __name__ == "__main__":
    import sys, json
    参数 = json.load(open("参数库/演示-完整参数.json", encoding="utf-8"))
    包 = 判定(sys.argv[1], 参数)
    包2 = 包.get("包") or {}
    print(f"后端 {包2.get('后端')} · 诊断 {包2.get('诊断')} · 清度 {包2.get('清度')}")
    for c in 包["结论"]:
        print(f"  [{c.判定}] {c.项} | {c.依据} | {c.说明}")
    for 名, 后 in 包["缺口"]:
        print(f"  · {名} — {后}")
