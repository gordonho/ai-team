# -*- coding: utf-8 -*-
"""把「真实高校报销单」接进判定引擎。

之前两条路是断的：
① 引擎要的是逐张票据（类型+金额+天数+人数），真实单子是「科目 × 金额」合计结构；
② 真实单子的档位来自「出差人职称」，而引擎要的是映射后的限额档名。

这个文件只做这两件事的翻译，不新增任何判定规则——判定仍是 check.py 那一套。
翻译不确定的地方一律进 缺口，不补默认值。
"""
import re
from decimal import Decimal
from datetime import date

import 读真实单
from check import 票据, 报销单

# 真实单科目 → 引擎费用类型（交通分科：省级办法只有一科，高校拆两科，不得合并）
科目映射 = {
    "住宿费": "住宿费",
    "伙食补助": "伙食补助",
    "交通补助": "交通补助",      # 城市间交通补助
    "市内交通费": "市内交通",
    "交通费": "城市间交通费",    # 旧版小计区
    "旅馆费": "住宿费",
    "邮费及长途电话费": "其他",
    "会议费": "其他",
    "其它费用": "其他",
    "其他费用": "其他",
}


def _日期(s):
    if not s:
        return None
    s = str(s).strip()
    m = re.match(r"(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})", s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def 推职级档(职称, 职级映射):
    """职称 → 参数表档名。映射表里没有就返回 None，绝不猜「其他人员」。"""
    if not 职称:
        return None
    原 = str(职称).strip()
    if 原 in 职级映射:
        return 职级映射[原]
    for 键, 档 in 职级映射.items():
        if 键 and 键 in 原:
            return 档
    return None


def 翻译(结果: dict, 参数: dict, 终点省份=None, 终点城市=None) -> tuple:
    """读真实单.分析() 的输出 → (报销单, 缺口列表)。

    参数给不了的信息（目的地、日期）允许外部指定；都不给就留在缺口里。
    """
    缺口 = [(g, g) if isinstance(g, str) else g for g in (结果.get("缺口") or [])]
    键值 = 结果.get("键值") or {}

    # ---- 档位 ----
    职称 = 键值.get("出差人职称") or 键值.get("职务职称")
    if 职称 and 推职级档(职称, 参数.get("职级映射") or {}) is None:
        缺口.append((f"职称「{职称}」", "不在参数表职级映射里，档位判不了——需补映射，不许默认归「其他人员」"))

    # ---- 行程 ----
    行程 = 结果.get("行程") or {}
    省 = (终点省份 or 行程.get("到达城市") or 键值.get("出差城市") or "").strip()
    市 = (终点城市 or 行程.get("到达城市") or 键值.get("出差城市") or "").strip()

    # ---- 日期 ----
    出发 = _日期(行程.get("出发日期")) or _日期(键值.get("出发日"))
    返程 = _日期(行程.get("到达日期")) or _日期(键值.get("返程日"))
    if not 出发 or not 返程:
        缺口.append(("行程日期", "为空或读不出，报销时限与天数核对无法成立"))

    # ---- 票据 ----
    票 = []
    for r in 结果.get("费用行") or []:
        类型 = 科目映射.get(r["科目"])
        if 类型 is None:
            缺口.append((f"科目「{r['科目']}」", "无对应费用类型，未纳入判定"))
            continue
        if r["金额"] is None:
            缺口.append((f"科目「{r['科目']}」", "金额未填，不按 0 参与计算"))
            continue
        票.append(票据(
            类型=类型,
            金额=r["金额"],
            天数=r.get("天数"),
            人数=r.get("人数"),
            单价=(Decimal(r["金额"]) / Decimal(r["天数"]) if r.get("天数") and r.get("天数") != 0 else None),
        ))
    for r in 结果.get("旧版小计") or []:
        类型 = 科目映射.get(r["科目"])
        if 类型 is None:
            缺口.append((f"旧版科目「{r['科目']}」", "无对应费用类型，未纳入判定"))
            continue
        if r["金额"] is None:
            缺口.append((f"旧版科目「{r['科目']}」", "金额未填，不按 0 参与计算"))
            continue
        票.append(票据(类型=类型, 金额=r["金额"]))

    单 = 报销单(
        单位=键值.get("出差单位") or "未填",
        # 直接把职称当职级传进去：引擎的 职级映射 负责翻成档名，
        # 这里绝不能再翻一次——之前翻成「其他人员」，引擎再查映射表查不到，
        # 好端端的可判单子被判成存疑。
        报销人职级=(职称 or "未填"),
        目的地省份=省 or "未填",
        目的地城市=市 or "未填",
        出发日=出发.isoformat() if 出发 else "1970-01-01",
        返程日=返程.isoformat() if 返程 else "1970-01-01",
        票据=票,
    )
    return 单, 缺口


def 总数核对(结果: dict) -> list:
    """单据自报的总计与明细合计算术比对。这条不属于判定规则，属于单据自洽性检查。"""
    一致 = 结果.get("总计一致")
    if 一致 is True:
        return []
    if 一致 is False:
        return [("总计金额",
                 f"单据自报 {结果['总计']} ≠ 明细合计 {结果['明细合计']}，"
                 f"差 {结果['总计'] - 结果['明细合计']} — 单据自身不自洽")]
    return []


def 全流程(路径, 参数, 表名=None, 终点省份=None, 终点城市=None):
    """真实单 → 判定结论。返回 dict。"""
    import check
    from 参数残缺 import 参数完整性

    结果 = 读真实单.分析(路径, 表名)
    单, 缺口 = 翻译(结果, 参数, 终点省份, 终点城市)
    缺口 = 总数核对(结果) + 缺口

    if not 单.票据:
        return {"结论": [], "缺口": 缺口 + [("票据明细", "没有任何可判定的票据明细，判定未执行")],
                "结果": 结果}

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
    return {"结论": 结论, "缺口": 缺口 + 参数完整性(参).检查(), "结果": 结果, "单": 单}
